"""Read-only Bitcoin deposit observer foundation.

No key derivation, signing, broadcasting, or balance crediting lives here.
Discovered transactions are normalized into durable txid:vout events.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from contextlib import contextmanager
import json
import sqlite3
import time
from typing import Any, Iterator, Mapping, Protocol

SATOSHIS_PER_BTC = Decimal("100000000")
SATOSHI = Decimal("0.00000001")

SEEN = "seen"
CONFIRMING = "confirming"
CONFIRMED = "confirmed"
CREDITED = "credited"
REORGED = "reorged"
DROPPED = "dropped"
VALID_STATES = frozenset({SEEN, CONFIRMING, CONFIRMED, CREDITED, REORGED, DROPPED})


class BtcObserverError(RuntimeError):
    pass


class BitcoinRpc(Protocol):
    def call(self, method: str, params: list[Any]) -> Any:
        ...


@dataclass(frozen=True)
class ObservedDeposit:
    event_id: str
    txid: str
    vout: int
    address: str
    owner_ref: str
    amount_sats: int
    confirmations: int
    block_hash: str | None
    block_height: int | None
    state: str
    first_seen_at: int
    last_seen_at: int
    credited_at: int | None
    requires_reconciliation: bool


def _hash256(value: object, error: str) -> str:
    result = str(value or "").strip().lower()
    if len(result) != 64 or any(ch not in "0123456789abcdef" for ch in result):
        raise BtcObserverError(error)
    return result


def _text(value: object, error: str, limit: int) -> str:
    result = str(value or "").strip()
    if not result or len(result) > limit:
        raise BtcObserverError(error)
    return result


def _strict_int(value: object, error: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BtcObserverError(error)
    if value < minimum:
        raise BtcObserverError(error)
    return value


def _btc_to_sats(value: object) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BtcObserverError("invalid_btc_amount") from exc
    if not amount.is_finite() or amount <= 0:
        raise BtcObserverError("invalid_btc_amount")
    quantized = amount.quantize(SATOSHI)
    if quantized != amount:
        raise BtcObserverError("btc_amount_below_satoshi_precision")
    return int((quantized * SATOSHIS_PER_BTC).to_integral_exact())


def _script_address(vout: Mapping[str, Any]) -> str | None:
    script = vout.get("scriptPubKey")
    if not isinstance(script, Mapping):
        return None
    direct = str(script.get("address") or "").strip()
    if direct:
        return direct
    addresses = script.get("addresses")
    if isinstance(addresses, list) and len(addresses) == 1:
        candidate = str(addresses[0] or "").strip()
        return candidate or None
    return None


def _state(confirmations: int, minimum: int) -> str:
    if confirmations <= 0:
        return SEEN
    if confirmations < minimum:
        return CONFIRMING
    return CONFIRMED


class BtcObserverStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            # sqlite3.Connection.__exit__ commits/rolls back but does not close
            # the handle. Closing is required for Windows temp-file cleanup and
            # releases WAL resources after each observer operation.
            con.close()

    def _init_db(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS btc_observer_deposits (
                    event_id TEXT PRIMARY KEY,
                    txid TEXT NOT NULL,
                    vout INTEGER NOT NULL,
                    address TEXT NOT NULL,
                    owner_ref TEXT NOT NULL,
                    amount_sats INTEGER NOT NULL,
                    confirmations INTEGER NOT NULL,
                    block_hash TEXT,
                    block_height INTEGER,
                    state TEXT NOT NULL,
                    first_seen_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    credited_at INTEGER,
                    requires_reconciliation INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(txid, vout)
                );
                CREATE INDEX IF NOT EXISTS idx_btc_observer_txid
                    ON btc_observer_deposits(txid);
                CREATE TABLE IF NOT EXISTS btc_observer_checkpoint (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    block_height INTEGER NOT NULL,
                    block_hash TEXT NOT NULL,
                    observed_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS btc_observer_meta (
                    key TEXT PRIMARY KEY,
                    value INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS btc_m1_evidence_cursor (
                    source_id TEXT PRIMARY KEY,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    evidence_digest TEXT NOT NULL CHECK(length(evidence_digest) = 64),
                    proposal_hash TEXT NOT NULL CHECK(length(proposal_hash) = 64),
                    tip_height INTEGER NOT NULL CHECK(tip_height >= 0),
                    tip_hash TEXT NOT NULL CHECK(length(tip_hash) = 64),
                    anchor_height INTEGER NOT NULL CHECK(anchor_height >= 0),
                    anchor_hash TEXT NOT NULL CHECK(length(anchor_hash) = 64),
                    observed_at INTEGER NOT NULL CHECK(observed_at > 0)
                );
                CREATE TABLE IF NOT EXISTS btc_m1_observer_heads (
                    source_id TEXT PRIMARY KEY,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    evidence_digest TEXT NOT NULL CHECK(length(evidence_digest) = 64),
                    tip_height INTEGER NOT NULL CHECK(tip_height >= 0),
                    tip_hash TEXT NOT NULL CHECK(length(tip_hash) = 64)
                );
                CREATE TABLE IF NOT EXISTS btc_m1_observer_publications (
                    source_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    previous_digest TEXT NOT NULL CHECK(length(previous_digest) = 64),
                    evidence_digest TEXT NOT NULL CHECK(length(evidence_digest) = 64),
                    tip_height INTEGER NOT NULL CHECK(tip_height >= 0),
                    tip_hash TEXT NOT NULL CHECK(length(tip_hash) = 64),
                    envelope_json TEXT NOT NULL,
                    PRIMARY KEY(source_id, sequence),
                    UNIQUE(source_id, evidence_digest)
                );
                CREATE TRIGGER IF NOT EXISTS btc_m1_observer_publication_no_update
                    BEFORE UPDATE ON btc_m1_observer_publications
                    BEGIN SELECT RAISE(ABORT, 'M1 observer publications are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS btc_m1_observer_publication_no_delete
                    BEFORE DELETE ON btc_m1_observer_publications
                    BEGIN SELECT RAISE(ABORT, 'M1 observer publications are immutable'); END;
                CREATE TABLE IF NOT EXISTS btc_m1_settlement_proposals (
                    proposal_hash TEXT PRIMARY KEY CHECK(length(proposal_hash) = 64),
                    intent_hash TEXT NOT NULL CHECK(length(intent_hash) = 64),
                    evidence_bundle_hash TEXT NOT NULL CHECK(length(evidence_bundle_hash) = 64),
                    payload_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL CHECK(created_at > 0)
                );
                CREATE TABLE IF NOT EXISTS btc_m1_control_events (
                    control_id TEXT NOT NULL CHECK(control_id IN ('evidence_registry','circuit_breaker')),
                    version INTEGER NOT NULL CHECK(version > 0),
                    digest TEXT NOT NULL CHECK(length(digest) = 64),
                    payload_json TEXT NOT NULL,
                    witness_acked INTEGER NOT NULL DEFAULT 0 CHECK(witness_acked IN (0,1)),
                    PRIMARY KEY(control_id, version),
                    UNIQUE(control_id, digest)
                );
                CREATE TRIGGER IF NOT EXISTS btc_m1_control_event_no_update
                    BEFORE UPDATE ON btc_m1_control_events
                    BEGIN SELECT RAISE(ABORT, 'M1 control events are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS btc_m1_control_event_no_delete
                    BEFORE DELETE ON btc_m1_control_events
                    BEGIN SELECT RAISE(ABORT, 'M1 control events are immutable'); END;
                DROP TRIGGER IF EXISTS btc_m1_control_event_no_update;
                CREATE TRIGGER IF NOT EXISTS btc_m1_control_event_ack_only
                    BEFORE UPDATE ON btc_m1_control_events
                    WHEN OLD.control_id != NEW.control_id OR OLD.version != NEW.version
                      OR OLD.digest != NEW.digest OR OLD.payload_json != NEW.payload_json
                      OR OLD.witness_acked != 0 OR NEW.witness_acked != 1
                    BEGIN SELECT RAISE(ABORT, 'M1 control event acknowledgment is monotonic'); END;
                CREATE TABLE IF NOT EXISTS btc_m1_v3_outbox (
                    proposal_hash TEXT PRIMARY KEY
                        REFERENCES btc_m1_settlement_proposals(proposal_hash),
                    request_digest TEXT NOT NULL UNIQUE
                        CHECK(length(request_digest) = 64),
                    request_json TEXT NOT NULL,
                    receipt_json TEXT,
                    CHECK(length(proposal_hash) = 64)
                );

                CREATE UNIQUE INDEX IF NOT EXISTS
                    btc_m1_v3_single_pending
                    ON btc_m1_v3_outbox((1))
                    WHERE receipt_json IS NULL;

                CREATE TRIGGER IF NOT EXISTS btc_m1_v3_outbox_no_delete
                    BEFORE DELETE ON btc_m1_v3_outbox
                    BEGIN
                        SELECT RAISE(ABORT, 'm1_v3_outbox_immutable');
                    END;

                CREATE TRIGGER IF NOT EXISTS btc_m1_v3_outbox_no_replace
                    BEFORE INSERT ON btc_m1_v3_outbox
                    WHEN EXISTS (
                        SELECT 1 FROM btc_m1_v3_outbox
                        WHERE proposal_hash = NEW.proposal_hash
                           OR request_digest = NEW.request_digest
                    )
                    BEGIN
                        SELECT RAISE(ABORT, 'm1_v3_outbox_immutable');
                    END;

                CREATE TRIGGER IF NOT EXISTS btc_m1_v3_outbox_ack_only
                    BEFORE UPDATE ON btc_m1_v3_outbox
                    WHEN OLD.proposal_hash IS NOT NEW.proposal_hash
                      OR OLD.request_digest IS NOT NEW.request_digest
                      OR OLD.request_json IS NOT NEW.request_json
                      OR OLD.receipt_json IS NOT NULL
                      OR NEW.receipt_json IS NULL
                    BEGIN
                        SELECT RAISE(ABORT, 'm1_v3_outbox_ack_only');
                    END;


                CREATE TRIGGER IF NOT EXISTS btc_m1_proposal_no_update
                    BEFORE UPDATE ON btc_m1_settlement_proposals
                    BEGIN SELECT RAISE(ABORT, 'm1_proposal_immutable'); END;
                CREATE TRIGGER IF NOT EXISTS btc_m1_proposal_no_delete
                    BEFORE DELETE ON btc_m1_settlement_proposals
                    BEGIN SELECT RAISE(ABORT, 'm1_proposal_immutable'); END;
                """
            )

    def m1_evidence_cursor(self, source_id: str) -> dict[str, Any] | None:
        """Return the last verified M1 source checkpoint, if one exists."""
        source_id = _text(source_id, "invalid_m1_evidence_source", 96)
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM btc_m1_evidence_cursor WHERE source_id=?", (source_id,)
            ).fetchone()
        return dict(row) if row else None

    def all_m1_evidence_cursors(self) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT * FROM btc_m1_evidence_cursor ORDER BY source_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def m1_control_state(self, control_id: str) -> dict[str, Any] | None:
        if control_id not in {"evidence_registry", "circuit_breaker"}:
            raise BtcObserverError("invalid_m1_control_id")
        with self._connect() as con:
            row = con.execute(
                "SELECT control_id,version,digest,payload_json,witness_acked FROM btc_m1_control_events WHERE control_id=? ORDER BY version DESC LIMIT 1",
                (control_id,),
            ).fetchone()
        if row is None:
            return None
        return {"control_id": row["control_id"], "version": row["version"],
                "digest": row["digest"], "payload": json.loads(row["payload_json"]),
                "witness_acked": bool(row["witness_acked"])}

    def acknowledge_m1_control_state(self, control_id: str, version: int, digest: str) -> None:
        if control_id not in {"evidence_registry", "circuit_breaker"}:
            raise BtcObserverError("invalid_m1_control_id")
        with self._connect() as con:
            cur = con.execute("UPDATE btc_m1_control_events SET witness_acked=1 WHERE control_id=? AND version=? AND digest=? AND witness_acked=0",
                              (control_id, version, digest))
            if cur.rowcount != 1:
                row = con.execute("SELECT witness_acked FROM btc_m1_control_events WHERE control_id=? AND version=? AND digest=?",
                                  (control_id, version, digest)).fetchone()
                if row is None or int(row["witness_acked"]) != 1:
                    raise BtcObserverError("m1_control_acknowledgment_conflict")

    def commit_m1_control_state(self, control_id: str, expected: Mapping[str, Any] | None,
                                target: Mapping[str, Any]) -> None:
        """Append a local monotonic control event before witness CAS.

        A pending local event is recoverable only when it exactly matches the
        signed state and the independent witness is at its immediate parent.
        """
        if control_id not in {"evidence_registry", "circuit_breaker"}:
            raise BtcObserverError("invalid_m1_control_id")
        target = dict(target)
        if set(target) != {"version", "digest", "payload"} or not isinstance(target["payload"], Mapping):
            raise BtcObserverError("invalid_m1_control_target")
        version = target["version"]
        digest = target["digest"]
        if (isinstance(version, bool) or not isinstance(version, int) or version < 1
                or not isinstance(digest, str) or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)):
            raise BtcObserverError("invalid_m1_control_target")
        payload = dict(target["payload"])
        previous_digest = payload.get("previous_digest")
        if not isinstance(previous_digest, str) or len(previous_digest) != 64:
            raise BtcObserverError("invalid_m1_control_target")
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute(
                    "SELECT control_id,version,digest,payload_json,witness_acked FROM btc_m1_control_events WHERE control_id=? ORDER BY version DESC LIMIT 1",
                    (control_id,),
                ).fetchone()
                current = ({"control_id": row["control_id"], "version": row["version"],
                            "digest": row["digest"], "payload": json.loads(row["payload_json"]),
                            "witness_acked": bool(row["witness_acked"])} if row else None)
                normalized_expected = None if expected is None else dict(expected)
                if current is not None and current["version"] == version and current["digest"] == digest and current["payload"] == payload:
                    con.commit()
                    return
                if current != normalized_expected:
                    raise BtcObserverError("m1_control_high_water_conflict")
                if current is None:
                    valid = version == 1 and previous_digest == "0" * 64
                else:
                    valid = version == int(current["version"]) + 1 and previous_digest == current["digest"]
                if not valid:
                    raise BtcObserverError("m1_control_sequence_invalid")
                con.execute("INSERT INTO btc_m1_control_events(control_id,version,digest,payload_json,witness_acked) VALUES(?,?,?,?,0)",
                            (control_id, version, digest, json.dumps(payload, sort_keys=True, separators=(",", ":"))))
                con.commit()
            except Exception:
                con.rollback()
                raise

    def m1_observer_head(self, source_id: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM btc_m1_observer_heads WHERE source_id=?", (source_id,)).fetchone()
        return dict(row) if row else None

    def m1_observer_publication(self, source_id: str, sequence: int) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM btc_m1_observer_publications WHERE source_id=? AND sequence=?", (source_id, sequence)).fetchone()
        return dict(row) if row else None

    def commit_m1_observer_publication(self, *, source_id: str, sequence: int,
                                       expected_sequence: int, expected_digest: str,
                                       previous_digest: str, evidence_digest: str,
                                       tip_height: int, tip_hash: str,
                                       envelope_json: str) -> None:
        """Append a signed observer envelope with a durable compare-and-set."""
        if not source_id or sequence != expected_sequence + 1 or previous_digest != expected_digest:
            raise BtcObserverError("m1_observer_sequence_invalid")
        for value, error in ((expected_digest, "invalid_m1_expected_digest"),
                             (previous_digest, "invalid_m1_previous_digest"),
                             (evidence_digest, "invalid_m1_evidence_digest"),
                             (tip_hash, "invalid_m1_tip_hash")):
            _hash256(value, error)
        if tip_height < 0:
            raise BtcObserverError("invalid_m1_tip_height")
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute("SELECT sequence,evidence_digest FROM btc_m1_observer_heads WHERE source_id=?", (source_id,)).fetchone()
                actual_sequence, actual_digest = (int(row["sequence"]), str(row["evidence_digest"])) if row else (0, "0" * 64)
                if actual_sequence == sequence and actual_digest == evidence_digest:
                    con.commit()
                    return
                if actual_sequence != expected_sequence or actual_digest != expected_digest:
                    raise BtcObserverError("m1_observer_head_conflict")
                con.execute("INSERT INTO btc_m1_observer_publications VALUES(?,?,?,?,?,?,?)",
                            (source_id, sequence, previous_digest, evidence_digest, tip_height, tip_hash, envelope_json))
                cur = con.execute("""INSERT INTO btc_m1_observer_heads(source_id,sequence,evidence_digest,tip_height,tip_hash)
                    VALUES(?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET sequence=excluded.sequence,
                    evidence_digest=excluded.evidence_digest,tip_height=excluded.tip_height,tip_hash=excluded.tip_hash
                    WHERE btc_m1_observer_heads.sequence=? AND btc_m1_observer_heads.evidence_digest=?""",
                    (source_id, sequence, evidence_digest, tip_height, tip_hash, expected_sequence, expected_digest))
                if cur.rowcount != 1:
                    raise BtcObserverError("m1_observer_head_conflict")
                con.commit()
            except Exception:
                con.rollback()
                raise

    def commit_m1_settlement_proposal(
        self, advances: list[Mapping[str, Any]], proposal: Mapping[str, Any],
        *, v3_request=None,
    ) -> None:
        """Atomically compare-and-advance evidence cursors and append a proposal.

        This is a local CAS, not an independent rollback witness. M2 must bind
        this state to the separately administered v0550 witness before any
        authorization, reservation, or signing claim can be made.
        """
        required = {
            "proposal_hash", "intent_hash", "evidence_bundle_hash", "payload_json", "created_at"
        }
        if set(proposal) != required:
            raise BtcObserverError("invalid_m1_settlement_proposal")
        if not advances:
            raise BtcObserverError("missing_m1_evidence_cursor_advance")

        request_json = None
        request_digest = None

        if v3_request is not None:

            from services.settlement_intent_m1 import (
                _canonical, _sha256, PROPOSAL_DOMAIN,
            )

            request_json = _canonical(v3_request).decode("ascii")
            request = json.loads(request_json)

            if len(request_json) > 1048576:
                raise BtcObserverError("m1_v3_request_too_large")

            if set(request) != {
                "request_version", "policy_identity", "proposal_hash",
                "proposal_payload", "signed_envelopes",
                "signed_manifest", "signed_breaker",
                "expected", "target",
            }:
                raise BtcObserverError("m1_v3_request_invalid")

            if (
                type(request["request_version"]) is not int
                or request["request_version"] != 3
                or request["proposal_hash"] != proposal["proposal_hash"]
                or _canonical(request["proposal_payload"]).decode("ascii")
                    != proposal["payload_json"]
                or _sha256(
                    PROPOSAL_DOMAIN + proposal["payload_json"].encode("ascii")
                ) != proposal["proposal_hash"]
            ):
                raise BtcObserverError("m1_v3_request_binding_mismatch")

            expected = {}
            target = {}

            for advance in advances:

                sid = advance["source_id"]

                if sid in target:
                    raise BtcObserverError("m1_v3_duplicate_source")

                expected[sid] = (
                    None
                    if advance["expected_sequence"] is None
                    else {
                        "sequence": advance["expected_sequence"],
                        "evidence_digest": advance["expected_digest"],
                        "proposal_hash": advance["expected_proposal_hash"],
                        "tip_height": advance["anchor_height"],
                        "tip_hash": advance["anchor_hash"],
                    }
                )

                target[sid] = {
                    "sequence": advance["sequence"],
                    "evidence_digest": advance["evidence_digest"],
                    "proposal_hash": proposal["proposal_hash"],
                    "tip_height": advance["tip_height"],
                    "tip_hash": advance["tip_hash"],
                }

            if (
                _canonical(request["expected"]) != _canonical(expected)
                or _canonical(request["target"]) != _canonical(target)
            ):
                raise BtcObserverError("m1_v3_checkpoint_binding_mismatch")

            request_digest = _sha256(
                b"thronos/m1/evidence-commit-request/v3"
                + bytes([10])
                + request_json.encode("ascii")
            )

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            try:

                count = con.execute(
                    "SELECT COUNT(*) FROM btc_m1_v3_outbox"
                ).fetchone()[0]

                if v3_request is None:

                    if count:
                        raise BtcObserverError("m1_v3_legacy_write_forbidden")

                else:

                    proposals = con.execute(
                        "SELECT COUNT(*) FROM btc_m1_settlement_proposals"
                    ).fetchone()[0]

                    if proposals != count:
                        raise BtcObserverError("m1_v3_legacy_history_forbidden")

                    if con.execute(
                        "SELECT 1 FROM btc_m1_v3_outbox "
                        "WHERE receipt_json IS NULL LIMIT 1"
                    ).fetchone() is not None:
                        raise BtcObserverError("m1_v3_pending_request_exists")

                for advance in advances:
                    source_id = _text(advance["source_id"], "invalid_m1_evidence_source", 96)
                    row = con.execute(
                        "SELECT sequence, evidence_digest, proposal_hash FROM btc_m1_evidence_cursor WHERE source_id=?",
                        (source_id,),
                    ).fetchone()
                    expected_sequence = advance["expected_sequence"]
                    expected_digest = advance["expected_digest"]
                    expected_proposal_hash = advance["expected_proposal_hash"]
                    if row is None:
                        if (expected_sequence is not None or expected_digest is not None
                                or expected_proposal_hash is not None):
                            raise BtcObserverError("m1_evidence_cursor_cas_conflict")
                    elif (expected_sequence is None or expected_digest is None
                          or expected_proposal_hash is None
                          or int(row["sequence"]) != int(expected_sequence)
                          or str(row["evidence_digest"]) != str(expected_digest)
                          or str(row["proposal_hash"]) != str(expected_proposal_hash)):
                        raise BtcObserverError("m1_evidence_cursor_cas_conflict")

                for advance in advances:
                    con.execute(
                        """INSERT INTO btc_m1_evidence_cursor
                               (source_id, sequence, evidence_digest, proposal_hash, tip_height, tip_hash,
                                anchor_height, anchor_hash, observed_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(source_id) DO UPDATE SET
                               sequence=excluded.sequence,
                               evidence_digest=excluded.evidence_digest,
                               proposal_hash=excluded.proposal_hash,
                               tip_height=excluded.tip_height,
                               tip_hash=excluded.tip_hash,
                               anchor_height=excluded.anchor_height,
                               anchor_hash=excluded.anchor_hash,
                               observed_at=excluded.observed_at""",
                        (advance["source_id"], advance["sequence"], advance["evidence_digest"],
                         proposal["proposal_hash"],
                         advance["tip_height"], advance["tip_hash"], advance["anchor_height"],
                         advance["anchor_hash"], advance["observed_at"]),
                    )
                con.execute(
                    """INSERT INTO btc_m1_settlement_proposals
                           (proposal_hash, intent_hash, evidence_bundle_hash, payload_json, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (proposal["proposal_hash"], proposal["intent_hash"],
                     proposal["evidence_bundle_hash"], proposal["payload_json"],
                     proposal["created_at"]),
                )

                if v3_request is not None:
                    con.execute(
                        "INSERT INTO btc_m1_v3_outbox "
                        "(proposal_hash,request_digest,request_json,receipt_json) "
                        "VALUES(?,?,?,NULL)",
                        (
                            proposal["proposal_hash"],
                            request_digest,
                            request_json,
                        ),
                    )

                con.commit()
            except Exception:
                con.rollback()
                raise

    def m1_v3_snapshot(self):

        with self._connect() as con:
            con.execute("BEGIN")

            proposals = con.execute(
                "SELECT COUNT(*) FROM btc_m1_settlement_proposals"
            ).fetchone()[0]

            outbox_count = con.execute(
                "SELECT COUNT(*) FROM btc_m1_v3_outbox"
            ).fetchone()[0]

            if proposals != outbox_count:
                raise BtcObserverError("m1_v3_legacy_history_forbidden")

            pending = con.execute(
                "SELECT o.*, p.payload_json "
                "FROM btc_m1_v3_outbox o "
                "JOIN btc_m1_settlement_proposals p "
                "ON p.proposal_hash=o.proposal_hash "
                "WHERE o.receipt_json IS NULL"
            ).fetchall()

            if len(pending) > 1:
                raise BtcObserverError("m1_v3_pending_conflict")

            rows = con.execute(
                "SELECT source_id,sequence,evidence_digest,"
                "tip_height,tip_hash,proposal_hash "
                "FROM btc_m1_evidence_cursor"
            ).fetchall()

            heads = {}

            for row in rows:
                value = dict(row)
                sid = value.pop("source_id")
                heads[sid] = value

            return (
                heads,
                dict(pending[0]) if pending else None,
            )

    def m1_v3_get_outbox(self, proposal_hash):

        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM btc_m1_v3_outbox WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()

            return dict(row) if row else None

    def m1_v3_acknowledge(self, proposal_hash, receipt):

        from services.settlement_intent_m1 import _canonical, _sha256

        receipt_json = _canonical(receipt).decode("ascii")
        receipt = json.loads(receipt_json)

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")

            row = con.execute(
                "SELECT * FROM btc_m1_v3_outbox WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()

            if row is None:
                raise BtcObserverError("m1_v3_outbox_missing")

            request = json.loads(row["request_json"])
            payload = request["proposal_payload"]

            digest = _sha256(
                b"thronos/m1/evidence-commit-request/v3"
                + bytes([10])
                + _canonical(request)
            )

            if (
                digest != row["request_digest"]
                or request["proposal_hash"] != proposal_hash
                or _canonical(request).decode("ascii") != row["request_json"]
            ):
                raise BtcObserverError("m1_v3_outbox_integrity_failure")

            expected = {
                "proposal_hash": proposal_hash,
                "request_digest": digest,
                "registry_revision": payload["trust_registry_revision"],
                "registry_digest": payload["trust_registry_digest"],
                "root_fingerprint": payload["trust_root_fingerprint"],
                "breaker_version": payload["circuit_breaker_version"],
                "breaker_digest": payload["circuit_breaker_digest"],
            }

            if set(receipt) != set(expected) | {"committed_at"}:
                raise BtcObserverError("m1_v3_receipt_invalid")

            actual = {
                key: value for key, value in receipt.items()
                if key != "committed_at"
            }

            if (
                _canonical(actual) != _canonical(expected)
                or type(receipt["committed_at"]) is not int
                or receipt["committed_at"] < payload["created_at"]
            ):
                raise BtcObserverError("m1_v3_receipt_binding_mismatch")

            if row["receipt_json"] is not None:

                if row["receipt_json"] != receipt_json:
                    raise BtcObserverError("m1_v3_receipt_conflict")

                return

            changed = con.execute(
                "UPDATE btc_m1_v3_outbox SET receipt_json=? "
                "WHERE proposal_hash=? AND receipt_json IS NULL",
                (receipt_json, proposal_hash),
            )

            if changed.rowcount != 1:
                raise BtcObserverError("m1_v3_acknowledgment_conflict")


    def get_m1_settlement_proposal(self, proposal_hash: str) -> dict[str, Any] | None:
        proposal_hash = _hash256(proposal_hash, "invalid_m1_proposal_hash")
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM btc_m1_settlement_proposals WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()
        return dict(row) if row else None

    def latest_m1_settlement_proposal(self) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM btc_m1_settlement_proposals ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _row(row: sqlite3.Row) -> ObservedDeposit:
        state = str(row["state"])
        if state not in VALID_STATES:
            raise BtcObserverError("invalid_persisted_observer_state")
        return ObservedDeposit(
            event_id=str(row["event_id"]),
            txid=str(row["txid"]),
            vout=int(row["vout"]),
            address=str(row["address"]),
            owner_ref=str(row["owner_ref"]),
            amount_sats=int(row["amount_sats"]),
            confirmations=int(row["confirmations"]),
            block_hash=str(row["block_hash"]) if row["block_hash"] else None,
            block_height=int(row["block_height"]) if row["block_height"] is not None else None,
            state=state,
            first_seen_at=int(row["first_seen_at"]),
            last_seen_at=int(row["last_seen_at"]),
            credited_at=int(row["credited_at"]) if row["credited_at"] is not None else None,
            requires_reconciliation=bool(row["requires_reconciliation"]),
        )

    def get(self, event_id: str) -> ObservedDeposit | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE event_id=?", (event_id,)
            ).fetchone()
        return self._row(row) if row else None

    def by_txid(self, txid: str) -> list[ObservedDeposit]:
        txid = _hash256(txid, "invalid_btc_txid")
        with self._connect() as con:
            rows = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE txid=? ORDER BY vout", (txid,)
            ).fetchall()
        return [self._row(row) for row in rows]

    def all_events(self) -> list[ObservedDeposit]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT * FROM btc_observer_deposits ORDER BY first_seen_at, event_id"
            ).fetchall()
        return [self._row(row) for row in rows]


    def mark_mempool_removed(
        self, txid: str, *, observed_at: int | None = None
    ) -> list[ObservedDeposit]:
        """Mark unconfirmed watched outputs as dropped after a ZMQ R event.

        Confirmed/credited rows are never changed by a mempool removal signal.
        A later reappearance of the same txid:vout can move DROPPED back to SEEN
        through the normal idempotent upsert path.
        """
        txid = _hash256(txid, "invalid_btc_txid")
        now = int(time.time()) if observed_at is None else int(observed_at)
        with self._connect() as con:
            con.execute(
                """UPDATE btc_observer_deposits
                   SET state=?, last_seen_at=?
                   WHERE txid=? AND block_hash IS NULL
                     AND state IN (?, ?)""",
                (DROPPED, now, txid, SEEN, DROPPED),
            )
            rows = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE txid=? ORDER BY vout",
                (txid,),
            ).fetchall()
        return [self._row(row) for row in rows]

    def next_sequence(self) -> int:
        """Atomically allocate a monotonic node-agent sequence number."""
        with self._connect() as con:
            row = con.execute(
                "SELECT value FROM btc_observer_meta WHERE key='node_agent_sequence'"
            ).fetchone()
            current = int(row["value"]) if row else 0
            next_value = current + 1
            con.execute(
                """INSERT INTO btc_observer_meta(key, value) VALUES('node_agent_sequence', ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (next_value,),
            )
        return next_value


    def set_meta_int(self, key: str, value: int) -> None:
        key = _text(key, "invalid_btc_observer_meta_key", 100)
        with self._connect() as con:
            con.execute(
                """INSERT INTO btc_observer_meta(key, value) VALUES(?, ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (key, int(value)),
            )

    def get_meta_int(self, key: str, default: int = 0) -> int:
        key = _text(key, "invalid_btc_observer_meta_key", 100)
        with self._connect() as con:
            row = con.execute(
                "SELECT value FROM btc_observer_meta WHERE key=?", (key,)
            ).fetchone()
        return int(row["value"]) if row else int(default)

    def upsert(
        self, *, txid: str, vout: int, address: str, owner_ref: str,
        amount_sats: int, confirmations: int, block_hash: str | None,
        block_height: int | None, minimum_confirmations: int, observed_at: int,
    ) -> ObservedDeposit:
        event_id = f"{txid}:{vout}"
        with self._connect() as con:
            old = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE event_id=?", (event_id,)
            ).fetchone()
            next_state = _state(confirmations, minimum_confirmations)
            reconcile = 0

            if old:
                if (
                    str(old["address"]) != address
                    or str(old["owner_ref"]) != owner_ref
                    or int(old["amount_sats"]) != amount_sats
                ):
                    raise BtcObserverError("btc_observer_event_identity_conflict")

                previous_hash = str(old["block_hash"] or "")
                current_hash = str(block_hash or "")
                lost_finality = (
                    str(old["state"]) in (CONFIRMED, CREDITED)
                    and confirmations < minimum_confirmations
                )
                block_changed = bool(previous_hash and current_hash and previous_hash != current_hash)
                block_disappeared = bool(previous_hash and not current_hash)
                reconcile = int(old["requires_reconciliation"])

                if lost_finality or block_changed or block_disappeared:
                    next_state = REORGED
                    reconcile = 1
                elif reconcile:
                    next_state = REORGED
                elif str(old["state"]) == CREDITED:
                    next_state = CREDITED
                elif str(old["state"]) == DROPPED and confirmations <= 0:
                    next_state = SEEN

                con.execute(
                    """UPDATE btc_observer_deposits
                       SET confirmations=?, block_hash=?, block_height=?, state=?,
                           last_seen_at=?, requires_reconciliation=?
                       WHERE event_id=?""",
                    (
                        confirmations, block_hash, block_height, next_state,
                        observed_at, reconcile, event_id,
                    ),
                )
            else:
                con.execute(
                    """INSERT INTO btc_observer_deposits
                       (event_id, txid, vout, address, owner_ref, amount_sats,
                        confirmations, block_hash, block_height, state,
                        first_seen_at, last_seen_at, credited_at,
                        requires_reconciliation)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,0)""",
                    (
                        event_id, txid, vout, address, owner_ref, amount_sats,
                        confirmations, block_hash, block_height, next_state,
                        observed_at, observed_at,
                    ),
                )

            row = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE event_id=?", (event_id,)
            ).fetchone()
        if row is None:
            raise BtcObserverError("btc_observer_state_write_failed")
        return self._row(row)

    def mark_credited(self, event_id: str, *, credited_at: int | None = None) -> ObservedDeposit:
        now = int(time.time()) if credited_at is None else int(credited_at)
        with self._connect() as con:
            global_flags = con.execute(
                """SELECT key, value FROM btc_observer_meta
                   WHERE key IN ('observer_reconciliation_required','zmq_gap_detected')"""
            ).fetchall()
            if any(int(flag["value"]) != 0 for flag in global_flags):
                raise BtcObserverError("btc_observer_global_reconciliation_required")
            row = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE event_id=?", (event_id,)
            ).fetchone()
            if not row:
                raise BtcObserverError("btc_observer_event_not_found")
            if int(row["requires_reconciliation"]):
                raise BtcObserverError("btc_observer_reconciliation_required")
            if str(row["state"]) == CREDITED:
                return self._row(row)
            if str(row["state"]) != CONFIRMED:
                raise BtcObserverError("btc_observer_event_not_final")
            con.execute(
                """UPDATE btc_observer_deposits
                   SET state=?, credited_at=?, last_seen_at=? WHERE event_id=?""",
                (CREDITED, now, now, event_id),
            )
            updated = con.execute(
                "SELECT * FROM btc_observer_deposits WHERE event_id=?", (event_id,)
            ).fetchone()
        if updated is None:
            raise BtcObserverError("btc_observer_state_write_failed")
        return self._row(updated)

    def save_checkpoint(self, height: int, block_hash: str, *, observed_at: int) -> None:
        if height < 0:
            raise BtcObserverError("invalid_btc_block_height")
        block_hash = _hash256(block_hash, "invalid_btc_block_hash")
        with self._connect() as con:
            con.execute(
                """INSERT INTO btc_observer_checkpoint
                   (singleton, block_height, block_hash, observed_at)
                   VALUES (1,?,?,?)
                   ON CONFLICT(singleton) DO UPDATE SET
                     block_height=excluded.block_height,
                     block_hash=excluded.block_hash,
                     observed_at=excluded.observed_at""",
                (height, block_hash, observed_at),
            )

    def checkpoint(self) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT block_height, block_hash, observed_at "
                "FROM btc_observer_checkpoint WHERE singleton=1"
            ).fetchone()
        return dict(row) if row else None


class BtcObserver:
    def __init__(
        self, rpc: BitcoinRpc, store: BtcObserverStore,
        watched_addresses: Mapping[str, str], *,
        minimum_confirmations: int = 6, now_fn=time.time,
    ) -> None:
        if minimum_confirmations < 1:
            raise BtcObserverError("invalid_minimum_confirmations")
        watched = {
            _text(address, "invalid_btc_address", 128):
            _text(owner_ref, "invalid_owner_ref", 200)
            for address, owner_ref in watched_addresses.items()
        }
        if not watched:
            raise BtcObserverError("no_watched_btc_addresses")
        self.rpc = rpc
        self.store = store
        self.watched_addresses = watched
        self.minimum_confirmations = minimum_confirmations
        self.now_fn = now_fn

    def _block_height(self, block_hash: str | None) -> int | None:
        if not block_hash:
            return None
        header = self.rpc.call("getblockheader", [block_hash, True])
        if not isinstance(header, Mapping):
            raise BtcObserverError("invalid_btc_block_header")
        raw_height = header.get("height")
        return _strict_int(raw_height, "invalid_btc_block_height")

    def observe_decoded_transaction(
        self,
        raw: Mapping[str, Any],
        *,
        confirmations: int = 0,
        block_hash: str | None = None,
        block_height: int | None = None,
    ) -> list[ObservedDeposit]:
        """Validate the full transaction before persisting watched outputs."""
        if not isinstance(raw, Mapping):
            raise BtcObserverError("btc_rpc_transaction_unavailable")
        txid = _hash256(raw.get("txid"), "invalid_btc_txid")
        confirmations = _strict_int(confirmations, "invalid_btc_confirmations")

        if block_hash:
            block_hash = _hash256(block_hash, "invalid_btc_block_hash")
        if block_height is not None:
            block_height = _strict_int(block_height, "invalid_btc_block_height")

        outputs = raw.get("vout")
        if not isinstance(outputs, list):
            raise BtcObserverError("invalid_btc_transaction_outputs")

        # Pre-validate every output first so a malformed later output can never
        # leave earlier watched outputs partially committed.
        prepared: list[tuple[int, str, str, int]] = []
        for output in outputs:
            if not isinstance(output, Mapping):
                raise BtcObserverError("invalid_btc_transaction_output")
            if "n" not in output:
                raise BtcObserverError("invalid_btc_vout")
            vout = _strict_int(output.get("n"), "invalid_btc_vout")
            address = _script_address(output)
            if not address or address not in self.watched_addresses:
                continue
            amount_sats = _btc_to_sats(output.get("value"))
            prepared.append(
                (vout, address, self.watched_addresses[address], amount_sats)
            )

        observed_at = int(self.now_fn())
        observed: list[ObservedDeposit] = []
        for vout, address, owner_ref, amount_sats in prepared:
            observed.append(
                self.store.upsert(
                    txid=txid,
                    vout=vout,
                    address=address,
                    owner_ref=owner_ref,
                    amount_sats=amount_sats,
                    confirmations=confirmations,
                    block_hash=block_hash,
                    block_height=block_height,
                    minimum_confirmations=self.minimum_confirmations,
                    observed_at=observed_at,
                )
            )
        return observed

    def observe_transaction(self, txid: str) -> list[ObservedDeposit]:
        """Legacy/read-only RPC lookup path for nodes with tx lookup available."""
        txid = _hash256(txid, "invalid_btc_txid")
        raw = self.rpc.call("getrawtransaction", [txid, True])
        if not isinstance(raw, Mapping):
            raise BtcObserverError("btc_rpc_transaction_unavailable")
        if _hash256(raw.get("txid"), "invalid_btc_txid") != txid:
            raise BtcObserverError("btc_rpc_txid_mismatch")

        raw_conf = raw.get("confirmations", 0)
        confirmations = _strict_int(raw_conf, "invalid_btc_confirmations")

        block_hash = str(raw.get("blockhash") or "").strip() or None
        if block_hash:
            block_hash = _hash256(block_hash, "invalid_btc_block_hash")
        block_height = self._block_height(block_hash)
        return self.observe_decoded_transaction(
            raw,
            confirmations=confirmations,
            block_hash=block_hash,
            block_height=block_height,
        )

    def observe_block(self, block: Mapping[str, Any]) -> list[ObservedDeposit]:
        """Scan a freshly announced decoded block (getblock verbosity=2)."""
        if not isinstance(block, Mapping):
            raise BtcObserverError("invalid_btc_block")
        block_hash = _hash256(block.get("hash"), "invalid_btc_block_hash")
        raw_height = block.get("height")
        height = _strict_int(raw_height, "invalid_btc_block_height")
        txs = block.get("tx")
        if not isinstance(txs, list):
            raise BtcObserverError("invalid_btc_block_transactions")

        observed: list[ObservedDeposit] = []
        for tx in txs:
            if not isinstance(tx, Mapping):
                raise BtcObserverError("invalid_btc_block_transaction")
            observed.extend(
                self.observe_decoded_transaction(
                    tx,
                    confirmations=1,
                    block_hash=block_hash,
                    block_height=height,
                )
            )
        return observed

    def reconcile_tip(self) -> list[ObservedDeposit]:
        """Recompute confirmations and detect reorgs using block-index RPC only."""
        raw_height = self.rpc.call("getblockcount", [])
        tip_height = _strict_int(raw_height, "invalid_btc_block_height")

        reconciled: list[ObservedDeposit] = []
        observed_at = int(self.now_fn())
        for event in self.store.all_events():
            if event.block_height is None or not event.block_hash:
                continue
            canonical_hash = _hash256(
                self.rpc.call("getblockhash", [event.block_height]),
                "invalid_btc_block_hash",
            )
            if canonical_hash != event.block_hash:
                reconciled.append(
                    self.store.upsert(
                        txid=event.txid,
                        vout=event.vout,
                        address=event.address,
                        owner_ref=event.owner_ref,
                        amount_sats=event.amount_sats,
                        confirmations=0,
                        block_hash=None,
                        block_height=None,
                        minimum_confirmations=self.minimum_confirmations,
                        observed_at=observed_at,
                    )
                )
                continue

            confirmations = max(1, tip_height - event.block_height + 1)
            reconciled.append(
                self.store.upsert(
                    txid=event.txid,
                    vout=event.vout,
                    address=event.address,
                    owner_ref=event.owner_ref,
                    amount_sats=event.amount_sats,
                    confirmations=confirmations,
                    block_hash=event.block_hash,
                    block_height=event.block_height,
                    minimum_confirmations=self.minimum_confirmations,
                    observed_at=observed_at,
                )
            )
        return reconciled

    def checkpoint_tip(self) -> dict[str, Any]:
        raw_height = self.rpc.call("getblockcount", [])
        height = _strict_int(raw_height, "invalid_btc_block_height")
        block_hash = _hash256(
            self.rpc.call("getblockhash", [height]), "invalid_btc_block_hash"
        )
        observed_at = int(self.now_fn())
        self.store.save_checkpoint(height, block_hash, observed_at=observed_at)
        checkpoint = self.store.checkpoint()
        if checkpoint is None:
            raise BtcObserverError("btc_observer_checkpoint_write_failed")
        return checkpoint
