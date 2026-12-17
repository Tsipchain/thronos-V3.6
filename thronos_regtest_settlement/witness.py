"""Mutually authenticated monotonic checkpoint witness for the Windows host."""
from __future__ import annotations

import hashlib
import json
import ssl
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.error import URLError
from urllib.request import Request, urlopen

from .security import ContractError, JOURNAL_CHECKPOINT_DOMAIN, canonical_json, digest_object, strict_json

WITNESS_PROFILE = "thronos-independent-regtest-rollback-witness-v0.5.4.8"


class CheckpointWitness(Protocol):
    def read(self) -> dict[str, Any]: ...
    def compare_and_set(self, expected: Mapping[str, Any], new_checkpoint: Mapping[str, Any]) -> dict[str, Any]: ...


class HttpsWitnessClient:
    def __init__(self, base_url: str, ca_file: str | Path, client_cert: str | Path, client_key: str | Path, ca_sha256: str):
        if not base_url.startswith("https://") or "@" in base_url or "?" in base_url or "#" in base_url:
            raise ContractError("WITNESS_URL_INVALID", "rollback witness requires a plain HTTPS URL without embedded credentials")
        actual = hashlib.sha256(Path(ca_file).read_bytes()).hexdigest()
        if actual != ca_sha256:
            raise ContractError("WITNESS_CA_PIN_MISMATCH", "witness CA certificate differs from its pinned SHA256")
        context = ssl.create_default_context(cafile=str(ca_file))
        context.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.base_url, self.context = base_url.rstrip("/"), context

    def _call(self, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        body = None if payload is None else canonical_json(dict(payload))
        req = Request(self.base_url + path, data=body, headers={"Content-Type": "application/json"} if body else {}, method="GET" if body is None else "POST")
        try:
            with urlopen(req, context=self.context, timeout=5) as response:
                result = strict_json(response.read())
        except (URLError, TimeoutError, OSError) as exc:
            raise ContractError("WITNESS_UNAVAILABLE", f"independent rollback witness unavailable ({type(exc).__name__})") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ContractError("WITNESS_REJECTED", "independent witness rejected checkpoint operation")
        return result

    def read(self) -> dict[str, Any]:
        result = self._call("/v1/checkpoint")
        if result.get("state") == "uninitialized" and result.get("checkpoint") is None:
            return {"state": "uninitialized", "checkpoint": None}
        if not isinstance(result.get("checkpoint"), dict):
            raise ContractError("WITNESS_RESPONSE_INVALID", "independent witness did not return a checkpoint")
        return result["checkpoint"]

    def compare_and_set(self, expected: Mapping[str, Any], new_checkpoint: Mapping[str, Any]) -> dict[str, Any]:
        return self._call("/v1/checkpoint", {"expected": dict(expected), "checkpoint": dict(new_checkpoint)})["checkpoint"]


class SQLiteWitness:
    """Independent-host service implementation. Callers must deploy on Windows separately."""
    def __init__(self, path: str | Path, *, genesis: Mapping[str, Any] | None = None, initialize: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA busy_timeout=15000")
        self.db.execute("CREATE TABLE IF NOT EXISTS witness_state (id INTEGER PRIMARY KEY CHECK(id=1), profile TEXT NOT NULL, authority_id TEXT NOT NULL, epoch INTEGER NOT NULL, sequence INTEGER NOT NULL, checkpoint_hash TEXT NOT NULL, previous_checkpoint_hash TEXT NOT NULL, payload_json TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS authority_rotations (rotation_id TEXT PRIMARY KEY, certificate_hash TEXT NOT NULL UNIQUE, from_epoch INTEGER NOT NULL UNIQUE, to_epoch INTEGER NOT NULL UNIQUE, previous_checkpoint_hash TEXT NOT NULL, checkpoint_hash TEXT NOT NULL UNIQUE, certificate_json TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS genesis_authorizations (bootstrap_id TEXT PRIMARY KEY, authorization_hash TEXT NOT NULL UNIQUE, authority_id TEXT NOT NULL, epoch INTEGER NOT NULL, registry_sha256 TEXT NOT NULL, checkpoint_hash TEXT NOT NULL UNIQUE, authorization_json TEXT NOT NULL)")
        # M1 monitoring has its own tables and CAS endpoints. These records are
        # never read by or translated into v0550 execution authorization state.
        self.db.execute("CREATE TABLE IF NOT EXISTS m1_evidence_checkpoints (source_id TEXT PRIMARY KEY, sequence INTEGER NOT NULL, evidence_digest TEXT NOT NULL, tip_height INTEGER NOT NULL, tip_hash TEXT NOT NULL, proposal_hash TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS m1_registry_state (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, digest TEXT NOT NULL, root_fingerprint TEXT NOT NULL, previous_digest TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS m1_circuit_breaker_state (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, digest TEXT NOT NULL, payload_json TEXT NOT NULL)")

        # M1-S2 durable evidence commit receipts.
        # Separate from v0550 execution authorization state.
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS m1_evidence_commit_receipts (
                proposal_hash TEXT PRIMARY KEY NOT NULL
                    CHECK(length(proposal_hash) = 64),
                request_digest TEXT NOT NULL
                    CHECK(length(request_digest) = 64),
                registry_revision INTEGER NOT NULL
                    CHECK(registry_revision > 0),
                registry_digest TEXT NOT NULL
                    CHECK(length(registry_digest) = 64),
                root_fingerprint TEXT NOT NULL
                    CHECK(length(root_fingerprint) = 64),
                breaker_version INTEGER NOT NULL
                    CHECK(breaker_version > 0),
                breaker_digest TEXT NOT NULL
                    CHECK(length(breaker_digest) = 64),
                receipt_json TEXT NOT NULL,
                committed_at INTEGER NOT NULL
                    CHECK(committed_at > 0)
            )
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_receipt_no_update
            BEFORE UPDATE ON m1_evidence_commit_receipts
            BEGIN
                SELECT RAISE(
                    ABORT, 'M1 evidence commit receipts are immutable'
                );
            END
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_receipt_no_delete
            BEFORE DELETE ON m1_evidence_commit_receipts
            BEGIN
                SELECT RAISE(
                    ABORT, 'M1 evidence commit receipts are immutable'
                );
            END
        """)
        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_receipt_no_replace
            BEFORE INSERT ON m1_evidence_commit_receipts
            WHEN EXISTS (
                SELECT 1
                FROM m1_evidence_commit_receipts
                WHERE proposal_hash = NEW.proposal_hash
            )
            BEGIN
                SELECT RAISE(
                    ABORT, 'M1 evidence commit receipt already exists'
                );
            END
        """)

        # M1-S2 immutable canonical commit request archive.
        # No historical backfill and no execution authority.
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS
                m1_evidence_commit_requests (
                    proposal_hash TEXT PRIMARY KEY NOT NULL
                        CHECK(
                            length(proposal_hash) = 64
                            AND proposal_hash
                                NOT GLOB '*[^0-9a-f]*'
                        ),
                    request_digest TEXT NOT NULL UNIQUE
                        CHECK(
                            length(request_digest) = 64
                            AND request_digest
                                NOT GLOB '*[^0-9a-f]*'
                        ),
                    request_json TEXT NOT NULL
                        CHECK(length(request_json) > 0),
                    committed_at INTEGER NOT NULL
                        CHECK(
                            typeof(committed_at) = 'integer'
                            AND committed_at > 0
                        )
                )
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_request_no_update
            BEFORE UPDATE ON m1_evidence_commit_requests
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit requests are immutable'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_request_no_delete
            BEFORE DELETE ON m1_evidence_commit_requests
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit requests are immutable'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_request_no_replace
            BEFORE INSERT ON m1_evidence_commit_requests
            WHEN EXISTS (
                SELECT 1
                FROM m1_evidence_commit_requests
                WHERE proposal_hash = NEW.proposal_hash
                   OR request_digest = NEW.request_digest
            )
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit request already exists'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_request_receipt_required
            BEFORE INSERT ON m1_evidence_commit_requests
            WHEN NOT EXISTS (
                SELECT 1
                FROM m1_evidence_commit_receipts
                WHERE proposal_hash = NEW.proposal_hash
                  AND request_digest = NEW.request_digest
                  AND committed_at = NEW.committed_at
            )
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 matching commit receipt required'
                );
            END
        """)

        # Immutable source-by-source checkpoint history.
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS
                m1_evidence_commit_history (
                    source_id TEXT NOT NULL
                        CHECK(length(source_id) > 0),
                    sequence INTEGER NOT NULL
                        CHECK(
                            typeof(sequence) = 'integer'
                            AND sequence > 0
                        ),
                    proposal_hash TEXT NOT NULL
                        CHECK(
                            length(proposal_hash) = 64
                            AND proposal_hash
                                NOT GLOB '*[^0-9a-f]*'
                        ),
                    request_digest TEXT NOT NULL
                        CHECK(
                            length(request_digest) = 64
                            AND request_digest
                                NOT GLOB '*[^0-9a-f]*'
                        ),
                    expected_json TEXT NOT NULL
                        CHECK(length(expected_json) > 0),
                    target_json TEXT NOT NULL
                        CHECK(length(target_json) > 0),
                    committed_at INTEGER NOT NULL
                        CHECK(
                            typeof(committed_at) = 'integer'
                            AND committed_at > 0
                        ),
                    PRIMARY KEY(source_id, sequence),
                    UNIQUE(source_id, proposal_hash)
                )
        """)

        self.db.execute("""
            CREATE INDEX IF NOT EXISTS
                m1_evidence_commit_history_proposal_idx
            ON m1_evidence_commit_history(proposal_hash)
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_history_no_update
            BEFORE UPDATE ON m1_evidence_commit_history
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit history is immutable'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_history_no_delete
            BEFORE DELETE ON m1_evidence_commit_history
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit history is immutable'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_history_no_replace
            BEFORE INSERT ON m1_evidence_commit_history
            WHEN EXISTS (
                SELECT 1
                FROM m1_evidence_commit_history
                WHERE source_id = NEW.source_id
                  AND (
                      sequence = NEW.sequence
                      OR proposal_hash = NEW.proposal_hash
                  )
            )
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 commit history already exists'
                );
            END
        """)

        self.db.execute("""
            CREATE TRIGGER IF NOT EXISTS
                m1_evidence_commit_history_archive_required
            BEFORE INSERT ON m1_evidence_commit_history
            WHEN NOT EXISTS (
                SELECT 1
                FROM m1_evidence_commit_requests AS request
                JOIN m1_evidence_commit_receipts AS receipt
                  ON receipt.proposal_hash = request.proposal_hash
                 AND receipt.request_digest = request.request_digest
                 AND receipt.committed_at = request.committed_at
                WHERE request.proposal_hash = NEW.proposal_hash
                  AND request.request_digest = NEW.request_digest
                  AND request.committed_at = NEW.committed_at
            )
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'M1 matching request and receipt required'
                );
            END
        """)

        row = self.db.execute("SELECT * FROM witness_state WHERE id=1").fetchone()
        if row is None and initialize:
            if genesis is None:
                raise ContractError("WITNESS_GENESIS_INVALID", "explicit witness bootstrap requires an epoch-1 genesis checkpoint")
            payload = dict(genesis)
            if payload != build_genesis(payload.get("authority_id", "")):
                raise ContractError("WITNESS_GENESIS_INVALID", "witness bootstrap must use the exact epoch-1 genesis checkpoint")
            self.db.execute("INSERT INTO witness_state VALUES(1,?,?,?,?,?,?,?)", (
                WITNESS_PROFILE, payload["authority_id"], payload["epoch"], payload["sequence"],
                payload["checkpoint_hash"], payload["previous_checkpoint_hash"], json.dumps(payload, sort_keys=True, separators=(",", ":"))))

    def read(self) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute("SELECT payload_json FROM witness_state WHERE id=1").fetchone()
            if not row:
                raise ContractError("WITNESS_NOT_INITIALIZED", "witness checkpoint is missing")
            return json.loads(row[0])

    def compare_and_set(self, expected: Mapping[str, Any], new_checkpoint: Mapping[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                current = self.read()
                if current != dict(expected):
                    raise ContractError("WITNESS_CAS_STALE", "witness checkpoint compare-and-set failed")
                if new_checkpoint.get("authority_id") != current.get("authority_id") or new_checkpoint.get("epoch") != current.get("epoch"):
                    raise ContractError("WITNESS_IDENTITY_MISMATCH", "witness identity/epoch cannot be changed")
                immutable_genesis_fields = ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash")
                for field in immutable_genesis_fields:
                    if new_checkpoint.get(field) != current.get(field):
                        raise ContractError("WITNESS_GENESIS_BINDING_CHANGED", "checkpoint cannot change its authorized genesis domain or registry")
                if new_checkpoint.get("sequence") != current.get("sequence", -1) + 1 or new_checkpoint.get("previous_checkpoint_hash") != current.get("checkpoint_hash"):
                    raise ContractError("WITNESS_SEQUENCE_INVALID", "witness sequence must advance by exactly one")
                if new_checkpoint.get("profile") != WITNESS_PROFILE or not new_checkpoint.get("event_id") or not new_checkpoint.get("journal_hash") or not new_checkpoint.get("status"):
                    raise ContractError("WITNESS_PAYLOAD_INVALID", "checkpoint profile, event, journal hash and status are required")
                if current.get("genesis_profile") == "thronos-regtest-v0550-fresh-genesis-v1" and current.get("status") == "initialized":
                    from .bootstrap import fresh_journal_bound_checkpoint
                    expected_bind = fresh_journal_bound_checkpoint(current)
                    if dict(new_checkpoint) != expected_bind:
                        raise ContractError("FRESH_GENESIS_BINDING_REQUIRED", "first v0550 fresh-genesis transition must atomically consume the one-time journal-binding checkpoint")
                hash_fields = {key: value for key, value in new_checkpoint.items() if key != "checkpoint_hash"}
                if digest_object(JOURNAL_CHECKPOINT_DOMAIN, hash_fields) != new_checkpoint.get("checkpoint_hash"):
                    raise ContractError("WITNESS_HASH_INVALID", "checkpoint hash does not match canonical checkpoint payload")
                encoded = json.dumps(dict(new_checkpoint), sort_keys=True, separators=(",", ":"))
                self.db.execute("UPDATE witness_state SET sequence=?,checkpoint_hash=?,previous_checkpoint_hash=?,payload_json=? WHERE id=1 AND sequence=? AND checkpoint_hash=?",
                    (new_checkpoint["sequence"], new_checkpoint["checkpoint_hash"], new_checkpoint["previous_checkpoint_hash"], encoded, current["sequence"], current["checkpoint_hash"]))
                if self.db.execute("SELECT changes()").fetchone()[0] != 1:
                    raise ContractError("WITNESS_CAS_STALE", "witness checkpoint compare-and-set lost")
                self.db.execute("COMMIT")
                return dict(new_checkpoint)
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def initialize_fresh_genesis(self, authorization: Mapping[str, Any], registry: Mapping[str, Any], *, now) -> dict[str, Any]:
        """Consume a dual-signed bootstrap only on an empty v0550 witness database."""
        from .bootstrap import fresh_genesis_checkpoint, verify_fresh_genesis_authorization
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if self.db.execute("SELECT 1 FROM witness_state WHERE id=1").fetchone():
                    raise ContractError("WITNESS_ALREADY_INITIALIZED", "fresh genesis cannot replace any initialized witness")
                if self.db.execute("SELECT 1 FROM authority_rotations LIMIT 1").fetchone():
                    raise ContractError("FRESH_GENESIS_NOT_EMPTY", "rotation history exists; fresh genesis is forbidden")
                if self.db.execute("SELECT 1 FROM genesis_authorizations LIMIT 1").fetchone():
                    raise ContractError("FRESH_GENESIS_AUTHORIZATION_REPLAYED", "bootstrap authorization was already consumed")
                tables = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                allowed_tables = {
                    "witness_state", "authority_rotations", "genesis_authorizations", "sqlite_sequence",
                    "m1_evidence_checkpoints", "m1_registry_state", "m1_circuit_breaker_state",
                }
                allowed_tables.update({
                    "m1_evidence_commit_receipts",
                    "m1_evidence_commit_requests",
                    "m1_evidence_commit_history",
                })
                unknown = tables - allowed_tables
                if unknown:
                    raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "witness contains unrecognized durable tables")
                for table in (
                    "m1_evidence_checkpoints", "m1_registry_state", "m1_circuit_breaker_state",
                    "m1_evidence_commit_receipts", "m1_evidence_commit_requests", "m1_evidence_commit_history",
                ):
                    if self.db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                        raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "M1 evidence state exists; a fresh execution genesis is forbidden")
                verified = verify_fresh_genesis_authorization(authorization, registry, now=now)
                genesis = fresh_genesis_checkpoint(authorization, registry, now=now)
                self.db.execute("INSERT INTO witness_state VALUES(1,?,?,?,?,?,?,?)", (
                    WITNESS_PROFILE, genesis["authority_id"], genesis["epoch"], genesis["sequence"],
                    genesis["checkpoint_hash"], genesis["previous_checkpoint_hash"],
                    json.dumps(genesis, sort_keys=True, separators=(",", ":"))))
                self.db.execute("INSERT INTO genesis_authorizations VALUES(?,?,?,?,?,?,?)", (
                    verified["bootstrap_id"], verified["authorization_hash"], verified["authority_id"],
                    verified["epoch"], verified["registry_sha256"], genesis["checkpoint_hash"],
                    json.dumps(dict(authorization), sort_keys=True, separators=(",", ":"))))
                self.db.execute("COMMIT")
                return genesis
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def rotate_epoch(self, certificate: Mapping[str, Any], old_registry: Mapping[str, Any],
                     new_registry: Mapping[str, Any]) -> dict[str, Any]:
        """Apply the one signed epoch transition; the old CAS path cannot change epoch."""
        from .rotation import rotation_checkpoint, verify_rotation_certificate
        verify_rotation_certificate(certificate, old_registry, new_registry)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                current = self.read()
                prior = dict(certificate["from_checkpoint"])
                target = rotation_checkpoint(prior, certificate)
                replay = self.db.execute("SELECT * FROM authority_rotations WHERE rotation_id=? OR certificate_hash=?",
                                         (certificate["rotation_id"], certificate["certificate_hash"])).fetchone()
                if current == target and replay:
                    if (replay["rotation_id"] != certificate["rotation_id"]
                            or replay["certificate_hash"] != certificate["certificate_hash"]
                            or replay["checkpoint_hash"] != target["checkpoint_hash"]):
                        raise ContractError("ROTATION_REPLAY_CONFLICT", "a different rotation already consumed this epoch")
                    self.db.execute("COMMIT")
                    return target
                if current != prior:
                    raise ContractError("ROTATION_CHECKPOINT_STALE", "witness is not at the exact checkpoint signed by the rotation certificate")
                collision = self.db.execute("SELECT 1 FROM authority_rotations WHERE from_epoch=? OR to_epoch=?",
                                            (certificate["from_epoch"], certificate["to_epoch"])).fetchone()
                if collision:
                    raise ContractError("ROTATION_EPOCH_REPLAYED", "authority epoch transition was already consumed")
                if target["epoch"] != current["epoch"] + 1 or target["sequence"] != current["sequence"] + 1:
                    raise ContractError("ROTATION_EPOCH_INVALID", "rotation must advance epoch and checkpoint sequence exactly once")
                encoded = json.dumps(target, sort_keys=True, separators=(",", ":"))
                cursor = self.db.execute(
                    "UPDATE witness_state SET epoch=?,sequence=?,checkpoint_hash=?,previous_checkpoint_hash=?,payload_json=? "
                    "WHERE id=1 AND authority_id=? AND epoch=? AND sequence=? AND checkpoint_hash=?",
                    (target["epoch"], target["sequence"], target["checkpoint_hash"], target["previous_checkpoint_hash"], encoded,
                     current["authority_id"], current["epoch"], current["sequence"], current["checkpoint_hash"]))
                if cursor.rowcount != 1:
                    raise ContractError("WITNESS_CAS_STALE", "rotation checkpoint compare-and-swap lost")
                self.db.execute("INSERT INTO authority_rotations VALUES(?,?,?,?,?,?,?)", (
                    certificate["rotation_id"], certificate["certificate_hash"], certificate["from_epoch"], certificate["to_epoch"],
                    current["checkpoint_hash"], target["checkpoint_hash"],
                    json.dumps(dict(certificate), sort_keys=True, separators=(",", ":"))))
                self.db.execute("COMMIT")
                return target
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    @staticmethod
    def _m1_hash(value: object) -> bool:
        return (isinstance(value, str) and len(value) == 64
                and all(char in "0123456789abcdef" for char in value))

    def m1_read_checkpoints(self) -> dict[str, dict[str, Any]]:
        with self.lock:
            rows = self.db.execute("SELECT source_id,sequence,evidence_digest,tip_height,tip_hash,proposal_hash FROM m1_evidence_checkpoints ORDER BY source_id").fetchall()
            return {row["source_id"]: {
                "sequence": row["sequence"], "evidence_digest": row["evidence_digest"],
                "tip_height": row["tip_height"], "tip_hash": row["tip_hash"],
                "proposal_hash": row["proposal_hash"],
            } for row in rows}



    def _m1_verify_evidence_commit_controls_locked(
        self,
        *,
        proposal_payload: Mapping[str, Any],
        signed_manifest: Mapping[str, Any],
        signed_breaker: Mapping[str, Any],
        root_public_key_b64: str,
        pinned_root_fingerprint: str,
    ):
        """Verify current controls inside caller-owned transaction."""

        import time

        from services.settlement_intent_m1 import (
            CircuitBreakerState,
            EvidenceTrustRegistry,
            M1Error,
        )

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_COMMIT_CONTROL_REJECTED",
                message,
            )

        if not self.db.in_transaction:
            reject("active transaction required")

        if not all(
            isinstance(value, Mapping)
            for value in (
                proposal_payload,
                signed_manifest,
                signed_breaker,
            )
        ):
            reject("invalid control objects")

        if (
            not isinstance(root_public_key_b64, str)
            or not root_public_key_b64
            or not isinstance(pinned_root_fingerprint, str)
            or not pinned_root_fingerprint
        ):
            reject("independent governance root required")

        payload = strict_json(
            canonical_json(dict(proposal_payload))
        )

        manifest = strict_json(
            canonical_json(dict(signed_manifest))
        )

        breaker_payload = strict_json(
            canonical_json(dict(signed_breaker))
        )

        current_registry = self.m1_read_registry_state()

        if current_registry is None:
            reject("current witness registry required")

        now = int(time.time())

        try:
            registry = EvidenceTrustRegistry.from_signed_manifest(
                manifest,
                root_public_key_b64=root_public_key_b64,
                pinned_root_fingerprint=pinned_root_fingerprint,
                now=now,
                minimum_revision=current_registry["revision"],
                expected_previous_digest=(
                    current_registry["previous_digest"]
                ),
            )

        except M1Error as exc:
            raise ContractError(
                "M1_EVIDENCE_COMMIT_CONTROL_REJECTED",
                "independent registry verification failed",
            ) from exc

        verified_registry = {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

        if verified_registry != current_registry:
            reject("registry differs from current witness state")

        if (
            type(payload.get("trust_registry_revision")) is not int
            or payload["trust_registry_revision"]
            != registry.revision
            or payload.get("trust_registry_digest")
            != registry.manifest_digest
            or payload.get("trust_root_fingerprint")
            != registry.root_fingerprint
        ):
            reject("proposal registry binding mismatch")

        current_breaker = self.m1_read_circuit_breaker()

        if current_breaker is None:
            reject("current witness breaker required")

        required_fields = {
            "domain",
            "state",
            "version",
            "changed_at",
            "expires_at",
            "previous_digest",
            "reason",
            "signatures",
        }

        if set(breaker_payload) != required_fields:
            reject("invalid signed breaker schema")

        if (
            breaker_payload["domain"]
            != "thronos/m1/circuit-breaker/v1"
            or breaker_payload["state"] != "closed"
        ):
            reject("signed CLOSED breaker required")

        for field in (
            "version",
            "changed_at",
            "expires_at",
        ):
            if (
                type(breaker_payload[field]) is not int
                or breaker_payload[field] < 1
            ):
                reject("invalid breaker integer")

        if not self._m1_hash(
            breaker_payload["previous_digest"]
        ):
            reject("invalid breaker previous digest")

        if not isinstance(breaker_payload["reason"], str):
            reject("invalid breaker reason")

        signatures = breaker_payload["signatures"]

        if not isinstance(signatures, list):
            reject("invalid breaker signatures")

        for item in signatures:
            if (
                not isinstance(item, dict)
                or set(item) != {"key_id", "signature_b64"}
                or not isinstance(item["key_id"], str)
                or not isinstance(item["signature_b64"], str)
            ):
                reject("invalid governance signature record")

        try:
            breaker = CircuitBreakerState(
                state=breaker_payload["state"],
                version=breaker_payload["version"],
                changed_at=breaker_payload["changed_at"],
                expires_at=breaker_payload["expires_at"],
                previous_digest=breaker_payload["previous_digest"],
                reason=breaker_payload["reason"],
                signatures=tuple(signatures),
            )

            breaker_digest = registry.verify_circuit_breaker(
                breaker,
                now=now,
            )

        except (M1Error, ValueError, TypeError) as exc:
            raise ContractError(
                "M1_EVIDENCE_COMMIT_CONTROL_REJECTED",
                "independent breaker verification failed",
            ) from exc

        verified_breaker = {
            "version": breaker.version,
            "digest": breaker_digest,
            "payload": breaker.as_record(),
        }

        if (
            canonical_json(verified_breaker)
            != canonical_json(current_breaker)
        ):
            reject("breaker differs from current witness state")

        if (
            type(payload.get("circuit_breaker_version")) is not int
            or payload["circuit_breaker_version"]
            != breaker.version
            or payload.get("circuit_breaker_digest")
            != breaker_digest
        ):
            reject("proposal breaker binding mismatch")

        if not self.db.in_transaction:
            reject("transaction ownership lost")

        return registry, breaker

    @staticmethod
    def _m1_versioned_request_digest(request):

        from services.settlement_intent_m1 import (
            _canonical,
            _sha256,
        )

        legacy_fields = {
            "expected",
            "target",
            "proposal_hash",
            "proposal_payload",
            "signed_manifest",
            "signed_breaker",
        }

        verified_fields = legacy_fields | {
            "request_version",
            "policy_identity",
            "signed_envelopes",
        }

        if type(request) is not dict:
            raise ContractError(
                "M1_REQUEST_SCHEMA_INVALID",
                "invalid evidence request",
            )

        if set(request) == legacy_fields:
            domain = b"thronos/m1/evidence-commit-request/v2"

        elif (
            set(request) == verified_fields
            and type(request["request_version"]) is int
            and request["request_version"] == 3
        ):
            domain = b"thronos/m1/evidence-commit-request/v3"

        else:
            raise ContractError(
                "M1_REQUEST_SCHEMA_INVALID",
                "unsupported evidence request version",
            )

        return _sha256(
            domain + bytes([10]) + _canonical(request)
        )

    def _m1_verify_v3_request_evidence(
        self,
        *,
        request,
        provider,
        registry,
        breaker,
        now,
    ):

        from services.settlement_intent_m1 import (
            IndependentSettlementEvidenceVerifier,
            PinnedSettlementPolicyProvider,
            M1Error,
        )

        if not self.db.in_transaction:
            raise ContractError(
                "M1_TRANSACTION_REQUIRED",
                "active transaction required",
            )

        if type(provider) is not PinnedSettlementPolicyProvider:
            raise ContractError(
                "M1_POLICY_PROVIDER_REQUIRED",
                "independently provisioned policy required",
            )

        if request.get("request_version") != 3:
            raise ContractError(
                "M1_REQUEST_SCHEMA_INVALID",
                "verified request version required",
            )

        try:

            verifier = IndependentSettlementEvidenceVerifier(
                provider,
                request["policy_identity"],
            )

            result = verifier.verify(
                proposal_hash=request["proposal_hash"],
                proposal_payload=request["proposal_payload"],
                signed_envelopes=request["signed_envelopes"],
                current_checkpoints=request["expected"],
                registry=registry,
                breaker=breaker,
                now=now,
            )

        except (M1Error, ValueError, TypeError, KeyError) as exc:
            raise ContractError(
                "M1_INDEPENDENT_EVIDENCE_REJECTED",
                "independent evidence verification failed",
            ) from exc

        if (
            result.get("verified") is not True
            or result.get("committed") is not False
            or result.get("policy_fingerprint") != provider.fingerprint
        ):
            raise ContractError(
                "M1_INDEPENDENT_EVIDENCE_REJECTED",
                "verification result mismatch",
            )

        return result


    def _m1_validate_evidence_commit_binding(
        self,
        expected: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        proposal_hash: str,
        proposal_payload: Mapping[str, Any],
        signed_manifest: Mapping[str, Any],
        signed_breaker: Mapping[str, Any],
        request_version=None,
        policy_identity=None,
        signed_envelopes=None,
    ) -> str:
        """Validate exact proposal/CAS binding without database writes."""

        from services.settlement_intent_m1 import (
            PROPOSAL_DOMAIN,
            _canonical,
            _sha256,
        )

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_COMMIT_BINDING_INVALID",
                message,
            )

        if not self._m1_hash(proposal_hash):
            reject("invalid proposal hash")

        for value in (
            expected,
            target,
            proposal_payload,
            signed_manifest,
            signed_breaker,
        ):
            if not isinstance(value, Mapping):
                reject("invalid commit request object")

        payload = dict(proposal_payload)

        calculated = _sha256(
            PROPOSAL_DOMAIN + _canonical(payload)
        )

        if calculated != proposal_hash:
            reject("proposal hash mismatch")

        if (
            payload.get("schema")
            != "thronos/settlement-intent-proposal/v0.5.6.0-m1"
            or payload.get("proposal_state") != "proposed_only"
            or payload.get("network") != "regtest"
        ):
            reject("invalid proposal scope")

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if field not in payload or payload[field] is not None:
                reject("proposal must remain non-executable")

        for field in (
            "trust_registry_revision",
            "circuit_breaker_version",
        ):
            if (
                type(payload.get(field)) is not int
                or payload[field] < 1
            ):
                reject("invalid control version")

        for field in (
            "trust_registry_digest",
            "trust_root_fingerprint",
            "circuit_breaker_digest",
            "evidence_bundle_hash",
            "intent_hash",
            "tip_hash",
        ):
            if not self._m1_hash(payload.get(field)):
                reject("invalid proposal digest field")

        if not expected or set(expected) != set(target):
            reject("invalid checkpoint source set")

        records = payload.get("source_checkpoints")
        source_ids = payload.get("evidence_sources")

        if (
            not isinstance(records, list)
            or not records
            or not isinstance(source_ids, list)
            or any(
                not isinstance(item, str) or not item
                for item in source_ids
            )
            or len(source_ids) != len(set(source_ids))
        ):
            reject("invalid proposal evidence sources")

        if set(source_ids) != set(target):
            reject("proposal source set mismatch")

        bound_expected = {}
        bound_target = {}

        required = {
            "source_id",
            "expected_sequence",
            "expected_digest",
            "expected_proposal_hash",
            "sequence",
            "evidence_digest",
            "tip_height",
            "tip_hash",
            "anchor_height",
            "anchor_hash",
            "observed_at",
        }

        for record in records:

            if (
                not isinstance(record, Mapping)
                or set(record) != required
            ):
                reject("invalid proposal checkpoint record")

            sid = record["source_id"]

            if (
                not isinstance(sid, str)
                or not sid
                or sid in bound_target
            ):
                reject("invalid or duplicate checkpoint source")

            for field in (
                "sequence",
                "tip_height",
                "anchor_height",
                "observed_at",
            ):
                if type(record[field]) is not int:
                    reject("invalid checkpoint integer")

            if (
                record["sequence"] < 1
                or record["tip_height"] < 0
                or record["anchor_height"] < 0
                or record["observed_at"] < 1
            ):
                reject("invalid checkpoint range")

            for field in (
                "evidence_digest",
                "tip_hash",
                "anchor_hash",
            ):
                if not self._m1_hash(record[field]):
                    reject("invalid checkpoint digest")

            if (
                record["tip_height"] != payload.get("tip_height")
                or record["tip_hash"] != payload["tip_hash"]
            ):
                reject("proposal tip mismatch")

            previous = record["expected_sequence"]

            if previous is None:

                if record["sequence"] != 1:
                    reject("invalid genesis sequence")

                bound_expected[sid] = None

            else:

                if (
                    type(previous) is not int
                    or previous < 1
                    or record["sequence"] != previous + 1
                ):
                    reject("invalid checkpoint sequence")

                if not self._m1_hash(
                    record["expected_digest"]
                ):
                    reject("invalid expected evidence digest")

                if not self._m1_hash(
                    record["expected_proposal_hash"]
                ):
                    reject("invalid expected proposal hash")

                bound_expected[sid] = {
                    "sequence": previous,
                    "evidence_digest": record["expected_digest"],
                    "tip_height": record["anchor_height"],
                    "tip_hash": record["anchor_hash"],
                    "proposal_hash": record["expected_proposal_hash"],
                }

            bound_target[sid] = {
                "sequence": record["sequence"],
                "evidence_digest": record["evidence_digest"],
                "tip_height": record["tip_height"],
                "tip_hash": record["tip_hash"],
                "proposal_hash": proposal_hash,
            }

        if set(bound_target) != set(source_ids):
            reject("checkpoint coverage mismatch")

        if _canonical(dict(expected)) != _canonical(bound_expected):
            reject("expected checkpoints differ from proposal")

        if _canonical(dict(target)) != _canonical(bound_target):
            reject("target checkpoints differ from proposal")

        manifest = dict(signed_manifest)
        breaker = dict(signed_breaker)

        if (
            type(manifest.get("revision")) is not int
            or manifest["revision"]
            != payload["trust_registry_revision"]
            or _sha256(_canonical(manifest))
            != payload["trust_registry_digest"]
        ):
            reject("registry manifest binding mismatch")

        if not manifest.get("signature_b64"):
            reject("signed registry manifest required")

        breaker_fields = {
            "domain",
            "state",
            "version",
            "changed_at",
            "expires_at",
            "previous_digest",
            "reason",
            "signatures",
        }

        if (
            set(breaker) != breaker_fields
            or breaker["domain"]
            != "thronos/m1/circuit-breaker/v1"
            or breaker["state"] != "closed"
            or type(breaker["version"]) is not int
            or breaker["version"]
            != payload["circuit_breaker_version"]
            or not isinstance(breaker["signatures"], list)
            or not breaker["signatures"]
        ):
            reject("signed CLOSED breaker required")

        breaker_body = {
            key: value
            for key, value in breaker.items()
            if key != "signatures"
        }

        if (
            _sha256(_canonical(breaker_body))
            != payload["circuit_breaker_digest"]
        ):
            reject("circuit breaker digest mismatch")

        request = {
            "proposal_hash": proposal_hash,
            "proposal_payload": payload,
            "expected": bound_expected,
            "target": bound_target,
            "signed_manifest": manifest,
            "signed_breaker": breaker,
        }


        if request_version is None:
            if policy_identity is not None or signed_envelopes is not None:
                reject("legacy request cannot contain v3 evidence")

        else:
            if type(request_version) is not int or request_version != 3:
                reject("unsupported verified request version")

            if type(policy_identity) is not dict or set(policy_identity) != {
                "policy_id", "policy_version", "policy_fingerprint",
                "service_id", "network",
            }:
                reject("invalid independent policy identity")

            if not self._m1_hash(policy_identity["policy_fingerprint"]):
                reject("invalid independent policy fingerprint")

            for field in (
                "policy_id", "policy_version", "service_id", "network",
            ):
                if type(policy_identity[field]) is not str:
                    reject("invalid independent policy field")

                if policy_identity[field] != payload.get(field):
                    reject("independent policy scope mismatch")

            if type(signed_envelopes) is not list:
                reject("signed evidence list required")

            if not 2 <= len(signed_envelopes) <= 64:
                reject("invalid signed evidence count")

            request.update({
                "request_version": 3,
                "policy_identity": policy_identity,
                "signed_envelopes": signed_envelopes,
            })

        return self._m1_versioned_request_digest(request)



    def _m1_verify_archived_evidence_commit_locked(
        self,
        *,
        request: Mapping[str, Any],
        receipt: Mapping[str, Any],
    ) -> None:
        """Verify durable archive and source history without writes."""

        from services.settlement_intent_m1 import (
            _canonical,
            _sha256,
        )

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_ARCHIVE_REJECTED",
                message,
            )

        if not self.db.in_transaction:
            reject("active transaction required")

        proposal_hash = request["proposal_hash"]

        if receipt.get("proposal_hash") != proposal_hash:
            reject("archive proposal identity mismatch")

        expected = request["expected"]
        target = request["target"]

        request_digest = receipt["request_digest"]
        committed_at = receipt["committed_at"]

        archive = self.db.execute(
            """
            SELECT proposal_hash, request_digest,
                   request_json, committed_at
            FROM m1_evidence_commit_requests
            WHERE proposal_hash=?
            """,
            (proposal_hash,),
        ).fetchone()

        if archive is None:
            reject("historical canonical archive missing")

        if (
            archive["proposal_hash"] != proposal_hash
            or archive["request_digest"] != request_digest
            or archive["committed_at"] != committed_at
        ):
            reject("historical archive metadata mismatch")

        try:

            archived_bytes = archive["request_json"].encode(
                "ascii"
            )

            archived_request = strict_json(archived_bytes)

            if _canonical(archived_request) != archived_bytes:
                reject("noncanonical historical archive")

            if archived_bytes != _canonical(request):
                reject("historical archive request mismatch")

            calculated_digest = self._m1_versioned_request_digest(archived_request)

            if calculated_digest != request_digest:
                reject("historical archive digest mismatch")

            verified_digest = (
                self._m1_validate_evidence_commit_binding(
                    **archived_request
                )
            )

        except ContractError:
            raise

        except (ValueError, TypeError, UnicodeError, AttributeError) as exc:
            raise ContractError(
                "M1_EVIDENCE_ARCHIVE_REJECTED",
                "invalid historical archive encoding",
            ) from exc

        if verified_digest != request_digest:
            reject("historical archive binding mismatch")

        rows = self.db.execute(
            """
            SELECT source_id, sequence, proposal_hash,
                   request_digest, expected_json,
                   target_json, committed_at
            FROM m1_evidence_commit_history
            WHERE proposal_hash=?
            ORDER BY source_id
            """,
            (proposal_hash,),
        ).fetchall()

        if len(rows) != len(target):
            reject("historical source coverage mismatch")

        seen = set()

        for row in rows:

            sid = row["source_id"]

            if sid not in target or sid in seen:
                reject("unexpected historical source")

            seen.add(sid)

            wanted = {
                "source_id": sid,
                "sequence": target[sid]["sequence"],
                "proposal_hash": proposal_hash,
                "request_digest": request_digest,
                "expected_json":
                    _canonical(expected[sid]).decode("ascii"),
                "target_json":
                    _canonical(target[sid]).decode("ascii"),
                "committed_at": committed_at,
            }

            if dict(row) != wanted:
                reject("historical source identity mismatch")

        if seen != set(target):
            reject("incomplete historical source coverage")

        if not self.db.in_transaction:
            reject("transaction ownership lost")



    def _m1_verify_commit_dependencies(
        self,
        known: set[str],
        dependencies: Mapping[str, set[str]],
    ) -> None:
        """Verify an acyclic ordering of complete atomic commits.

        Pure dependency validation without database access.
        """

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_GLOBAL_HISTORY_REJECTED",
                message,
            )

        if set(dependencies) != known:
            reject("global dependency coverage mismatch")

        for proposal_hash in known:

            if not self._m1_hash(proposal_hash):
                reject("invalid dependency proposal identity")

        for parents in dependencies.values():

            if not isinstance(parents, set):
                reject("invalid dependency parent set")

            if any(
                not self._m1_hash(parent)
                for parent in parents
            ):
                reject("invalid dependency predecessor identity")

        children = {
            proposal_hash: set()
            for proposal_hash in known
        }

        remaining = {}

        for proposal_hash, parents in dependencies.items():

            if not parents.issubset(known):
                reject("missing global predecessor receipt")

            remaining[proposal_hash] = len(parents)

            for parent in parents:

                children[parent].add(proposal_hash)

        ready = [
            proposal_hash
            for proposal_hash in sorted(known)
            if remaining[proposal_hash] == 0
        ]

        resolved = 0

        while ready:

            proposal_hash = ready.pop()

            resolved += 1

            for child in children[proposal_hash]:

                remaining[child] -= 1

                if remaining[child] == 0:
                    ready.append(child)

        if resolved != len(known):
            reject("global atomic commit dependency cycle")

    def _m1_verify_global_evidence_history_locked(
        self,
    ) -> dict[str, dict[str, Any]]:
        """Reconstruct and verify all durable M1 evidence history.

        Caller must own the Witness lock and transaction.
        This method performs no database writes.
        """

        from services.settlement_intent_m1 import (
            _canonical,
        )

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_GLOBAL_HISTORY_REJECTED",
                message,
            )

        if not self.db.in_transaction:
            reject("active transaction required")

        receipt_rows = self.db.execute(
            """
            SELECT *
            FROM m1_evidence_commit_receipts
            ORDER BY proposal_hash
            """
        ).fetchall()

        archive_rows = self.db.execute(
            """
            SELECT proposal_hash, request_digest,
                   request_json, committed_at
            FROM m1_evidence_commit_requests
            ORDER BY proposal_hash
            """
        ).fetchall()

        receipts = {
            row["proposal_hash"]: dict(row)
            for row in receipt_rows
        }

        archives = {
            row["proposal_hash"]: dict(row)
            for row in archive_rows
        }

        if len(receipts) != len(receipt_rows):
            reject("duplicate global receipt identity")

        if len(archives) != len(archive_rows):
            reject("duplicate global archive identity")

        if set(receipts) != set(archives):
            reject("global receipt archive coverage mismatch")

        verified_requests = {}
        expected_history = {}
        dependencies = {}

        for proposal_hash in sorted(receipts):

            stored = receipts[proposal_hash]
            archive = archives[proposal_hash]

            if not self._m1_hash(proposal_hash):
                reject("invalid global proposal identity")

            try:

                archived_bytes = archive["request_json"].encode(
                    "ascii"
                )

                request = strict_json(archived_bytes)

                if not isinstance(request, dict):
                    reject("invalid global archived request")

                self._m1_versioned_request_digest(request)

                if request["proposal_hash"] != proposal_hash:
                    reject("global archive proposal mismatch")

                if _canonical(request) != archived_bytes:
                    reject("noncanonical global archive")

                digest = (
                    self._m1_validate_evidence_commit_binding(
                        **request
                    )
                )

                payload = request["proposal_payload"]

                committed_at = stored["committed_at"]

                if (
                    type(committed_at) is not int
                    or committed_at < 1
                ):
                    reject("invalid global commit timestamp")

                receipt = {
                    "proposal_hash": proposal_hash,
                    "request_digest": digest,
                    "registry_revision":
                        payload["trust_registry_revision"],
                    "registry_digest":
                        payload["trust_registry_digest"],
                    "root_fingerprint":
                        payload["trust_root_fingerprint"],
                    "breaker_version":
                        payload["circuit_breaker_version"],
                    "breaker_digest":
                        payload["circuit_breaker_digest"],
                    "committed_at": committed_at,
                }

                for field, value in receipt.items():

                    if canonical_json(stored[field]) != canonical_json(
                        value
                    ):
                        reject("global receipt metadata mismatch")

                if canonical_json(
                    strict_json(stored["receipt_json"])
                ) != canonical_json(receipt):
                    reject("global receipt content mismatch")

                self._m1_verify_archived_evidence_commit_locked(
                    request=request,
                    receipt=receipt,
                )

            except ContractError:
                raise

            except (
                ValueError,
                TypeError,
                UnicodeError,
                AttributeError,
                KeyError,
            ) as exc:

                raise ContractError(
                    "M1_EVIDENCE_GLOBAL_HISTORY_REJECTED",
                    "invalid durable global history record",
                ) from exc

            verified_requests[proposal_hash] = request

            dependencies[proposal_hash] = set()

            for sid, desired in request["target"].items():

                previous = request["expected"][sid]

                key = (sid, desired["sequence"])

                if key in expected_history:
                    reject("duplicate global source sequence")

                expected_history[key] = {
                    "proposal_hash": proposal_hash,
                    "expected": previous,
                    "target": desired,
                    "committed_at": committed_at,
                }

                if previous is not None:

                    predecessor = previous["proposal_hash"]

                    if predecessor == proposal_hash:
                        reject("self referenced historical commit")

                    dependencies[proposal_hash].add(
                        predecessor
                    )

        # Every persisted history row must belong to a
        # verified complete archived request.
        history_rows = self.db.execute(
            """
            SELECT source_id, sequence, proposal_hash
            FROM m1_evidence_commit_history
            ORDER BY source_id, sequence
            """
        ).fetchall()

        seen = set()

        for row in history_rows:

            key = (
                row["source_id"],
                row["sequence"],
            )

            if key in seen:
                reject("duplicate persisted history sequence")

            seen.add(key)

            wanted = expected_history.get(key)

            if wanted is None:
                reject("unbound global history row")

            if row["proposal_hash"] != wanted["proposal_hash"]:
                reject("global history proposal mismatch")

        if seen != set(expected_history):
            reject("global source history coverage mismatch")

        # Reconstruct each source from sequence one.
        heads = {}
        previous_times = {}

        for key in sorted(expected_history):

            sid, sequence = key
            record = expected_history[key]

            old = heads.get(sid)

            if old is None:

                if sequence != 1:
                    reject("global history genesis missing")

                if record["expected"] is not None:
                    reject("global genesis predecessor invalid")

            else:

                if sequence != old["sequence"] + 1:
                    reject("global history sequence gap")

                if _canonical(
                    record["expected"]
                ) != _canonical(old):
                    reject("global predecessor identity mismatch")

                if record["committed_at"] < previous_times[sid]:
                    reject("global history timestamp rollback")

                desired = record["target"]

                if desired["tip_height"] < old["tip_height"]:
                    reject("global chain height rollback")

                if (
                    desired["tip_height"] == old["tip_height"]
                    and desired["tip_hash"] != old["tip_hash"]
                ):
                    reject("global chain tip identity conflict")

            heads[sid] = record["target"]

            previous_times[sid] = record["committed_at"]

        # Verify ordering of complete atomic commits.
        self._m1_verify_commit_dependencies(
            set(verified_requests),
            dependencies,
        )

        # Current checkpoints must match every reconstructed
        # source head, including the complete source set.
        current = self.m1_read_checkpoints()

        if set(current) != set(heads):
            reject("global high water source coverage mismatch")

        for sid, wanted in heads.items():

            actual = current[sid]

            sequence = actual.get("sequence")

            if type(sequence) is not int or sequence < 1:
                reject("invalid global high water sequence")

            if sequence < wanted["sequence"]:
                reject("global checkpoint rollback detected")

            if sequence > wanted["sequence"]:
                reject("unverified global checkpoint advancement")

            if _canonical(actual) != _canonical(wanted):
                reject("global checkpoint identity mismatch")

        if not self.db.in_transaction:
            reject("transaction ownership lost")

        return heads

    def m1_read_current_committed_proposal(
        self, *, proposal_hash, request_digest, nonce, policy_provider,
        root_public_key_b64, pinned_root_fingerprint,
    ):
        """Read an already committed v3 proposal at its current verified head.

        No commit retry, no receipt insertion, no checkpoint advance.
        The caller must provision policy and root independently.
        """
        import time
        from services.settlement_intent_m1 import PinnedSettlementPolicyProvider, _canonical

        def reject(message):
            raise ContractError("M2_COMMITTED_ADMISSION_REJECTED", message)

        if (type(policy_provider) is not PinnedSettlementPolicyProvider
                or any(not self._m1_hash(v) for v in (proposal_hash, request_digest, nonce))):
            reject("invalid committed admission query")

        with self.lock:
            if self.db.in_transaction:
                reject("unexpected existing transaction")
            self.db.execute("BEGIN")
            try:
                row = self.db.execute(
                    "SELECT * FROM m1_evidence_commit_receipts WHERE proposal_hash=?",
                    (proposal_hash,),
                ).fetchone()
                archive = self.db.execute(
                    "SELECT request_json, request_digest FROM m1_evidence_commit_requests WHERE proposal_hash=?",
                    (proposal_hash,),
                ).fetchone()
                if row is None or archive is None:
                    reject("durable committed proposal required")
                if row["request_digest"] != request_digest or archive["request_digest"] != request_digest:
                    reject("committed request identity differs")
                request = strict_json(archive["request_json"])
                if (type(request) is not dict or type(request.get("request_version")) is not int
                        or request["request_version"] != 3 or request.get("proposal_hash") != proposal_hash
                        or _canonical(request).decode("ascii") != archive["request_json"]
                        or self._m1_validate_evidence_commit_binding(**request) != request_digest):
                    reject("invalid archived v3 request")
                payload = request["proposal_payload"]
                receipt = strict_json(row["receipt_json"])
                wanted = {
                    "proposal_hash": proposal_hash,
                    "request_digest": request_digest,
                    "registry_revision": payload["trust_registry_revision"],
                    "registry_digest": payload["trust_registry_digest"],
                    "root_fingerprint": payload["trust_root_fingerprint"],
                    "breaker_version": payload["circuit_breaker_version"],
                    "breaker_digest": payload["circuit_breaker_digest"],
                    "committed_at": row["committed_at"],
                }
                if (_canonical(receipt) != _canonical(wanted)
                        or any(row[k] != v for k, v in wanted.items())
                        or type(receipt["committed_at"]) is not int
                        or not payload["created_at"] <= receipt["committed_at"] <= int(time.time())):
                    reject("invalid durable receipt")
                self._m1_verify_archived_evidence_commit_locked(request=request, receipt=receipt)
                heads = self._m1_verify_global_evidence_history_locked()
                if any(_canonical(heads.get(sid)) != _canonical(target)
                       for sid, target in request["target"].items()):
                    reject("proposal is not at the current verified head")
                registry, breaker = self._m1_verify_evidence_commit_controls_locked(
                    proposal_payload=payload, signed_manifest=request["signed_manifest"],
                    signed_breaker=request["signed_breaker"], root_public_key_b64=root_public_key_b64,
                    pinned_root_fingerprint=pinned_root_fingerprint,
                )
                checked_at = int(time.time())
                verification = self._m1_verify_v3_request_evidence(
                    request=request, provider=policy_provider, registry=registry,
                    breaker=breaker, now=checked_at,
                )
                return {
                    "schema": "thronos/m2/committed-admission/v1",
                    "network": "regtest", "nonce": nonce, "receipt": receipt,
                    "registry_state": self.m1_read_registry_state(),
                    "verification": verification, "execution_enabled": False,
                }
            finally:
                # A verification query never commits anything, even on success.
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")


    def m1_commit_control_bound_evidence_batch(
        self,
        expected: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        proposal_hash: str,
        proposal_payload: Mapping[str, Any],
        signed_manifest: Mapping[str, Any],
        signed_breaker: Mapping[str, Any],
        root_public_key_b64: str,
        pinned_root_fingerprint: str,
        request_version=None,
        policy_identity=None,
        signed_envelopes=None,
        policy_provider=None,
    ) -> dict[str, Any]:
        """Atomically bind M1 checkpoints to verified controls.

        Internal staging interface. Not an execution authorization.
        """

        import time

        def reject(message):
            raise ContractError(
                "M1_EVIDENCE_COMMIT_REJECTED",
                message,
            )

        # Detach request objects from mutable caller data.
        request = strict_json(canonical_json({
            "expected": dict(expected),
            "target": dict(target),
            "proposal_hash": proposal_hash,
            "proposal_payload": dict(proposal_payload),
            "signed_manifest": dict(signed_manifest),
            "signed_breaker": dict(signed_breaker),
        }))

        if request_version is not None:

            if type(request_version) is not int or request_version != 3:
                reject("unsupported evidence request version")

            from services.settlement_intent_m1 import (
                PinnedSettlementPolicyProvider,
                M1Error,
            )

            if type(policy_provider) is not PinnedSettlementPolicyProvider:
                reject("independent policy provider required")

            if type(policy_identity) is not dict:
                reject("independent policy identity required")

            if type(signed_envelopes) is not list:
                reject("signed evidence list required")

            request.update(strict_json(canonical_json({
                "request_version": 3,
                "policy_identity": policy_identity,
                "signed_envelopes": signed_envelopes,
            })))

            try:
                policy_provider.resolve(
                    **request["policy_identity"]
                )
            except (M1Error, TypeError) as exc:
                raise ContractError(
                    "M1_POLICY_IDENTITY_REJECTED",
                    "independent policy mismatch",
                ) from exc

        elif (
            policy_identity is not None
            or signed_envelopes is not None
            or policy_provider is not None
        ):
            reject("legacy commit cannot use verified request arguments")


        expected = request["expected"]
        target = request["target"]
        payload = request["proposal_payload"]
        manifest = request["signed_manifest"]
        breaker_payload = request["signed_breaker"]

        if (
            not self._m1_hash(pinned_root_fingerprint)
            or payload.get("trust_root_fingerprint")
            != pinned_root_fingerprint
        ):
            reject("independent root pin mismatch")

        # Independently bind the supplied root public key to
        # the configured fingerprint before either commit path.
        import base64
        import binascii
        import hashlib
        import hmac

        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey,
        )

        if (
            not isinstance(root_public_key_b64, str)
            or len(root_public_key_b64) != 44
        ):
            reject("invalid independent root public key encoding")

        try:
            root_bytes = base64.b64decode(
                root_public_key_b64.encode("ascii"),
                validate=True,
            )

        except (ValueError, UnicodeError, binascii.Error) as exc:

            raise ContractError(
                "M1_EVIDENCE_COMMIT_REJECTED",
                "invalid independent root public key encoding",
            ) from exc

        if len(root_bytes) != 32:
            reject("invalid independent root public key length")

        if (
            base64.b64encode(root_bytes).decode("ascii")
            != root_public_key_b64
        ):
            reject("noncanonical independent root public key encoding")

        try:
            Ed25519PublicKey.from_public_bytes(root_bytes)

        except (ValueError, TypeError) as exc:

            raise ContractError(
                "M1_EVIDENCE_COMMIT_REJECTED",
                "invalid independent Ed25519 root public key",
            ) from exc

        calculated_root_fingerprint = (
            hashlib.sha256(root_bytes).hexdigest()
        )

        if not hmac.compare_digest(
            calculated_root_fingerprint,
            pinned_root_fingerprint,
        ):
            reject("independent root public key fingerprint mismatch")

        with self.lock:

            if self.db.in_transaction:
                reject("unexpected existing transaction")

            self.db.execute("BEGIN IMMEDIATE")

            try:

                request_digest = (
                    self._m1_validate_evidence_commit_binding(
                        **request
                    )
                )

                # Historical recovery requires an exact
                # committed request identity.
                row = self.db.execute(
                    "SELECT * FROM "
                    "m1_evidence_commit_receipts "
                    "WHERE proposal_hash=?",
                    (proposal_hash,),
                ).fetchone()

                receipt_fields = {
                    "proposal_hash": proposal_hash,
                    "request_digest": request_digest,
                    "registry_revision":
                        payload["trust_registry_revision"],
                    "registry_digest":
                        payload["trust_registry_digest"],
                    "root_fingerprint":
                        payload["trust_root_fingerprint"],
                    "breaker_version":
                        payload["circuit_breaker_version"],
                    "breaker_digest":
                        payload["circuit_breaker_digest"],
                }

                if row is not None:

                    stored = dict(row)

                    for field, value in receipt_fields.items():
                        if stored.get(field) != value:
                            reject("historical receipt conflict")

                    receipt = strict_json(
                        stored["receipt_json"]
                    )

                    historical = {
                        **receipt_fields,
                        "committed_at": stored["committed_at"],
                    }

                    if canonical_json(receipt) != canonical_json(
                        historical
                    ):
                        reject("historical receipt integrity mismatch")

                    if (
                        type(receipt["committed_at"]) is not int
                        or receipt["committed_at"] < 1
                    ):
                        reject("invalid historical commit timestamp")

                    self._m1_verify_archived_evidence_commit_locked(
                        request=request,
                        receipt=receipt,
                    )

                    # Historical recovery requires complete durable
                    # history, not merely a matching old checkpoint.
                    historical_heads = (
                        self._m1_verify_global_evidence_history_locked()
                    )

                    # The verified global history includes this exact
                    # archived request and every subsequent commit.
                    # Never recover a receipt beyond the verified head.
                    for source_id, historical_target in target.items():

                        head = historical_heads.get(source_id)

                        if head is None:
                            reject("historical verified head missing")

                        head_sequence = head.get("sequence")
                        historical_sequence = (
                            historical_target["sequence"]
                        )

                        if (
                            type(head_sequence) is not int
                            or head_sequence < 1
                        ):
                            reject("invalid historical verified head")

                        if head_sequence < historical_sequence:
                            reject("historical receipt beyond verified head")

                        if (
                            head_sequence == historical_sequence
                            and canonical_json(head)
                            != canonical_json(historical_target)
                        ):
                            reject("historical verified head identity mismatch")

                    if not self.db.in_transaction:
                        reject("transaction ownership lost")

                    # A historical receipt is not a new
                    # authorization under current governance.
                    self.db.execute("COMMIT")

                    return receipt

                # Verify complete existing durable history
                # before accepting any fresh evidence commit.
                verified_heads = (
                    self._m1_verify_global_evidence_history_locked()
                )

                # Establish a fresh transaction clock baseline
                # before independent governance verification.
                verification_started_at = int(time.time())

                if verification_started_at < 1:
                    reject("invalid witness time")

                # Fresh commits require independently
                # verified current governance controls.
                registry, breaker = (
                    self._m1_verify_evidence_commit_controls_locked(
                        proposal_payload=payload,
                        signed_manifest=manifest,
                        signed_breaker=breaker_payload,
                        root_public_key_b64=root_public_key_b64,
                        pinned_root_fingerprint=pinned_root_fingerprint,
                    )
                )

                def verify_expiration(now):

                    if now < 1:
                        reject("invalid witness time")

                    if now < registry.not_before:
                        reject("registry not yet valid")

                    if now >= registry.expires_at:
                        reject("registry expired before commit")

                    if now < breaker.changed_at:
                        reject("breaker not yet valid")

                    if now >= breaker.expires_at:
                        reject("breaker expired before commit")

                controls_verified_at = int(time.time())

                if controls_verified_at < verification_started_at:
                    reject("witness clock moved backwards")

                verify_expiration(controls_verified_at)

                current = verified_heads

                # Never turn previously advanced checkpoints
                # into a new control-bound receipt.
                for source_id, wanted in expected.items():

                    if current.get(source_id) != wanted:
                        reject(
                            "checkpoint conflict or missing "
                            "historical receipt"
                        )


                if request_version == 3:

                    self._m1_verify_v3_request_evidence(
                        request=request,
                        provider=policy_provider,
                        registry=registry,
                        breaker=breaker,
                        now=controls_verified_at,
                    )

                ok = self._m1_compare_and_advance_batch_locked(
                    expected,
                    target,
                    proposal_hash=proposal_hash,
                )

                if ok is not True:
                    reject("evidence CAS rejected")

                updated = self.m1_read_checkpoints()

                for source_id, desired in target.items():

                    if updated.get(source_id) != desired:
                        reject("checkpoint advancement mismatch")

                committed_at = int(time.time())

                if committed_at < controls_verified_at:
                    reject("witness clock moved backwards")

                verify_expiration(committed_at)

                receipt = {
                    **receipt_fields,
                    "committed_at": committed_at,
                }

                self.db.execute(
                    """
                    INSERT INTO m1_evidence_commit_receipts (
                        proposal_hash,
                        request_digest,
                        registry_revision,
                        registry_digest,
                        root_fingerprint,
                        breaker_version,
                        breaker_digest,
                        receipt_json,
                        committed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt["proposal_hash"],
                        receipt["request_digest"],
                        receipt["registry_revision"],
                        receipt["registry_digest"],
                        receipt["root_fingerprint"],
                        receipt["breaker_version"],
                        receipt["breaker_digest"],
                        canonical_json(receipt).decode("utf-8"),
                        committed_at,
                    ),
                )

                # Archive the exact canonical request.
                # This remains inside the receipt/CAS transaction.
                from services.settlement_intent_m1 import (
                    _canonical,
                    _sha256,
                )

                archive_bytes = _canonical(request)

                archive_digest = self._m1_versioned_request_digest(request)

                if archive_digest != request_digest:
                    reject("canonical archive digest mismatch")

                archive_insert = self.db.execute(
                    """
                    INSERT INTO m1_evidence_commit_requests (
                        proposal_hash,
                        request_digest,
                        request_json,
                        committed_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        proposal_hash,
                        request_digest,
                        archive_bytes.decode("ascii"),
                        committed_at,
                    ),
                )

                if archive_insert.rowcount != 1:
                    reject("canonical request archive insertion failed")

                # Retain exact predecessor and target checkpoints
                # for each source in this committed batch.
                for source_id in sorted(target):

                    history_insert = self.db.execute(
                        """
                        INSERT INTO m1_evidence_commit_history (
                            source_id,
                            sequence,
                            proposal_hash,
                            request_digest,
                            expected_json,
                            target_json,
                            committed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            source_id,
                            target[source_id]["sequence"],
                            proposal_hash,
                            request_digest,
                            _canonical(
                                expected[source_id]
                            ).decode("ascii"),
                            _canonical(
                                target[source_id]
                            ).decode("ascii"),
                            committed_at,
                        ),
                    )

                    if history_insert.rowcount != 1:
                        reject("source history insertion failed")

                # Verify all staged archive/history rows before
                # the final expiration check and atomic commit.
                archive_row = self.db.execute(
                    """
                    SELECT proposal_hash, request_digest,
                           request_json, committed_at
                    FROM m1_evidence_commit_requests
                    WHERE proposal_hash=?
                    """,
                    (proposal_hash,),
                ).fetchone()

                archive_expected = {
                    "proposal_hash": proposal_hash,
                    "request_digest": request_digest,
                    "request_json": archive_bytes.decode("ascii"),
                    "committed_at": committed_at,
                }

                if (
                    archive_row is None
                    or dict(archive_row) != archive_expected
                ):
                    reject("staged canonical archive mismatch")

                history_rows = self.db.execute(
                    """
                    SELECT source_id, sequence, proposal_hash,
                           request_digest, expected_json,
                           target_json, committed_at
                    FROM m1_evidence_commit_history
                    WHERE proposal_hash=?
                    ORDER BY source_id
                    """,
                    (proposal_hash,),
                ).fetchall()

                if len(history_rows) != len(target):
                    reject("staged history coverage mismatch")

                for history_row in history_rows:

                    sid = history_row["source_id"]

                    if sid not in target:
                        reject("unexpected staged history source")

                    history_expected = {
                        "source_id": sid,
                        "sequence": target[sid]["sequence"],
                        "proposal_hash": proposal_hash,
                        "request_digest": request_digest,
                        "expected_json": _canonical(
                            expected[sid]
                        ).decode("ascii"),
                        "target_json": _canonical(
                            target[sid]
                        ).decode("ascii"),
                        "committed_at": committed_at,
                    }

                    if dict(history_row) != history_expected:
                        reject("staged history identity mismatch")

                # Verify the complete staged history before
                # the final expiration check and durable COMMIT.
                final_heads = (
                    self._m1_verify_global_evidence_history_locked()
                )

                expected_heads = {
                    **verified_heads,
                    **target,
                }

                if canonical_json(final_heads) != canonical_json(
                    expected_heads
                ):
                    reject("global staged head identity mismatch")

                # Recheck expiration after every write,
                # immediately before COMMIT.
                final_now = int(time.time())

                if final_now < committed_at:
                    reject("witness clock moved backwards")

                verify_expiration(final_now)

                if request_version == 3:

                    self._m1_verify_v3_request_evidence(
                        request=request,
                        provider=policy_provider,
                        registry=registry,
                        breaker=breaker,
                        now=final_now,
                    )

                    after_verification = int(time.time())

                    if after_verification < final_now:
                        reject("witness clock moved backwards")

                    verify_expiration(after_verification)

                    policy = policy_provider.resolve(
                        **request["policy_identity"]
                    )

                    for envelope in request["signed_envelopes"]:

                        if after_verification >= envelope["expires_at"]:
                            reject("evidence expired before commit")

                        if (
                            after_verification - envelope["observed_at"]
                            > policy.max_evidence_age_seconds
                        ):
                            reject("evidence became stale before commit")

                    if (
                        after_verification - payload["created_at"]
                        > policy.max_evidence_age_seconds
                    ):
                        reject("proposal became stale before commit")

                self.db.execute("COMMIT")

                return receipt

            except BaseException:

                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")

                raise

    def m1_compare_and_advance_batch(
        self,
        expected: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        proposal_hash: str,
    ) -> bool:

        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")

            try:
                ok = self._m1_compare_and_advance_batch_locked(
                    expected,
                    target,
                    proposal_hash=proposal_hash,
                )

                if ok is not True:
                    self.db.execute("ROLLBACK")
                    return False

                self.db.execute("COMMIT")
                return True

            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def _m1_compare_and_advance_batch_locked(
        self,
        expected: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        proposal_hash: str,
    ) -> bool:

        """Evidence CAS inside caller-owned write transaction."""

        if not self.db.in_transaction:
            raise ContractError(
                "M1_EVIDENCE_TRANSACTION_REQUIRED",
                "Evidence CAS requires an active transaction",
            )

        if (
            not expected
            or set(expected) != set(target)
            or not self._m1_hash(proposal_hash)
        ):
            raise ContractError(
                "M1_EVIDENCE_REQUEST_INVALID",
                "M1 evidence checkpoint batch is malformed",
            )

        current = self.m1_read_checkpoints()
        for source_id, wanted in expected.items():
            actual = current.get(source_id)
            desired = target[source_id]
            if not isinstance(source_id, str) or not source_id or not isinstance(desired, Mapping):
                raise ContractError("M1_EVIDENCE_REQUEST_INVALID", "M1 evidence checkpoint row is malformed")
            desired = dict(desired)
            if set(desired) != {"sequence", "evidence_digest", "tip_height", "tip_hash", "proposal_hash"}:
                raise ContractError("M1_EVIDENCE_REQUEST_INVALID", "M1 evidence checkpoint fields are malformed")
            if (not self._m1_hash(desired["evidence_digest"]) or not self._m1_hash(desired["tip_hash"])
                    or desired["proposal_hash"] != proposal_hash
                    or not isinstance(desired["sequence"], int) or isinstance(desired["sequence"], bool)
                    or not isinstance(desired["tip_height"], int) or isinstance(desired["tip_height"], bool)):
                raise ContractError("M1_EVIDENCE_REQUEST_INVALID", "M1 evidence checkpoint values are malformed")
            if actual == desired:
                continue
            if actual != wanted:
                return False
            expected_sequence = 1 if wanted is None else int(wanted["sequence"]) + 1
            if desired["sequence"] != expected_sequence:
                raise ContractError("M1_EVIDENCE_SEQUENCE_INVALID", "M1 evidence sequence must advance by one")
        for source_id, desired in target.items():
            self.db.execute(
                "INSERT INTO m1_evidence_checkpoints VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(source_id) DO UPDATE SET sequence=excluded.sequence,evidence_digest=excluded.evidence_digest,tip_height=excluded.tip_height,tip_hash=excluded.tip_hash,proposal_hash=excluded.proposal_hash",
                (source_id, desired["sequence"], desired["evidence_digest"], desired["tip_height"], desired["tip_hash"], desired["proposal_hash"]))
        return True

    def _rollback_false(self) -> bool:
        self.db.execute("ROLLBACK")
        return False

    def m1_read_registry_state(self) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT revision,digest,root_fingerprint,previous_digest FROM m1_registry_state WHERE id=1").fetchone()
            return dict(row) if row else None

    def m1_compare_and_set_registry(self, expected: Mapping[str, Any] | None, target: Mapping[str, Any]) -> bool:
        fields = {"revision", "digest", "root_fingerprint", "previous_digest"}
        target = dict(target)
        if (set(target) != fields or not isinstance(target["revision"], int) or isinstance(target["revision"], bool)
                or target["revision"] < 1 or any(not self._m1_hash(target[key]) for key in fields - {"revision"})):
            raise ContractError("M1_REGISTRY_REQUEST_INVALID", "M1 registry checkpoint is malformed")

        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                ok = self._m1_registry_cas_locked(expected, target)
                self.db.execute("COMMIT" if ok else "ROLLBACK")
                return ok
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def _m1_registry_cas_locked(self, expected, target):
        if not self.db.in_transaction:
            raise RuntimeError("M1 registry transaction required")

        current = self.m1_read_registry_state()

        if current == target:
            return True

        if current != (dict(expected) if expected is not None else None):
            return False

        if current is None:
            valid = (
                target["revision"] == 1
                and target["previous_digest"] == "0" * 64
            )
        else:
            valid = (
                target["revision"] == current["revision"] + 1
                and target["previous_digest"] == current["digest"]
                and target["root_fingerprint"] == current["root_fingerprint"]
            )

        if not valid:
            raise ContractError(
                "M1_REGISTRY_SEQUENCE_INVALID",
                "M1 registry must advance monotonically under its pinned root",
            )

        self.db.execute(
            "INSERT INTO m1_registry_state VALUES(1,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "revision=excluded.revision,"
            "digest=excluded.digest,"
            "root_fingerprint=excluded.root_fingerprint,"
            "previous_digest=excluded.previous_digest",
            (
                target["revision"],
                target["digest"],
                target["root_fingerprint"],
                target["previous_digest"],
            ),
        )

        return True

    def m1_compare_and_set_signed_registry(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
        root_public_key_b64: str,
        pinned_root_fingerprint: str,
    ) -> bool:
        import time
        from services.settlement_intent_m1 import EvidenceTrustRegistry, M1Error

        fields = {'revision', 'digest', 'root_fingerprint', 'previous_digest'}

        if not isinstance(target, Mapping) or set(target) != fields:
            raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid signed registry target")

        target = dict(target)

        if type(target['revision']) is not int or target['revision'] < 1:
            raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid registry revision")

        if any(not self._m1_hash(target[k]) for k in fields - {'revision'}):
            raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid registry digest fields")

        if expected is not None:
            if not isinstance(expected, Mapping) or set(expected) != fields:
                raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid expected registry state")
            expected = dict(expected)
            if type(expected['revision']) is not int or expected['revision'] < 1:
                raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid expected revision")
            if any(not self._m1_hash(expected[k]) for k in fields - {'revision'}):
                raise ContractError("M1_REGISTRY_REQUEST_INVALID", "invalid expected digest fields")

        if not isinstance(signed_manifest, Mapping):
            raise ContractError("M1_SIGNED_MANIFEST_REQUIRED", "signed registry manifest required")

        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                current = self.m1_read_registry_state()

                if current == target:
                    minimum_revision = current['revision']
                    parent_digest = current['previous_digest']
                elif current is None:
                    minimum_revision = 1
                    parent_digest = '0' * 64
                else:
                    minimum_revision = current['revision'] + 1
                    parent_digest = current['digest']

                try:
                    verified = EvidenceTrustRegistry.from_signed_manifest(
                        signed_manifest,
                        root_public_key_b64=root_public_key_b64,
                        pinned_root_fingerprint=pinned_root_fingerprint,
                        now=int(time.time()),
                        minimum_revision=minimum_revision,
                        expected_previous_digest=parent_digest,
                    )
                except M1Error as exc:
                    raise ContractError("M1_REGISTRY_SIGNATURE_REJECTED", "independent manifest verification failed") from exc

                verified_target = {
                    'revision': verified.revision,
                    'digest': verified.manifest_digest,
                    'root_fingerprint': verified.root_fingerprint,
                    'previous_digest': verified.previous_digest,
                }

                if verified_target != target:
                    raise ContractError("M1_REGISTRY_TARGET_MISMATCH", "signed manifest does not match CAS target")

                ok = self._m1_registry_cas_locked(expected, verified_target)

                if not ok:
                    self.db.execute("ROLLBACK")
                    return False

                commit_now = int(time.time())

                if not verified.not_before <= commit_now < verified.expires_at:
                    raise ContractError(
                        "M1_REGISTRY_EXPIRED_BEFORE_COMMIT",
                        "registry validity changed before commit",
                    )

                self.db.execute("COMMIT")
                return True
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def m1_read_circuit_breaker(self) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT version,digest,payload_json FROM m1_circuit_breaker_state WHERE id=1").fetchone()
            if not row:
                return None
            return {"version": row["version"], "digest": row["digest"], "payload": strict_json(row["payload_json"])}

    def m1_compare_and_set_circuit_breaker(self, expected: Mapping[str, Any] | None, target: Mapping[str, Any]) -> bool:
        target = dict(target)
        if set(target) != {"version", "digest", "payload"} or not isinstance(target["payload"], Mapping):
            raise ContractError("M1_CIRCUIT_BREAKER_REQUEST_INVALID", "M1 circuit breaker state is malformed")
        payload = dict(target["payload"])
        if (set(payload) != {"domain", "state", "version", "changed_at", "expires_at", "previous_digest", "reason", "signatures"}
                or payload.get("domain") != "thronos/m1/circuit-breaker/v1"
                or payload.get("state") not in {"open", "closed"}
                or payload.get("version") != target.get("version")
                or not isinstance(payload.get("signatures"), list)
                or not isinstance(payload.get("changed_at"), int) or isinstance(payload.get("changed_at"), bool)
                or not isinstance(payload.get("expires_at"), int) or isinstance(payload.get("expires_at"), bool)
                or not self._m1_hash(payload.get("previous_digest"))):
            raise ContractError("M1_CIRCUIT_BREAKER_REQUEST_INVALID", "M1 circuit breaker fields are invalid")
        body = {key: value for key, value in payload.items() if key != "signatures"}
        digest = hashlib.sha256(canonical_json(body)).hexdigest()
        if (not isinstance(target.get("version"), int) or isinstance(target.get("version"), bool)
                or target["version"] < 1 or digest != target.get("digest")):
            raise ContractError("M1_CIRCUIT_BREAKER_DIGEST_INVALID", "M1 circuit breaker digest is invalid")
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                ok = self._m1_circuit_breaker_cas_locked(
                    expected, target
                )
                self.db.execute("COMMIT" if ok else "ROLLBACK")
                return ok
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def m1_compare_and_set_signed_circuit_breaker(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
        root_public_key_b64: str,
        pinned_root_fingerprint: str,
    ) -> bool:
        import time

        from services.settlement_intent_m1 import (
            CircuitBreakerState,
            EvidenceTrustRegistry,
            M1Error,
        )

        fields = {"version", "digest", "payload"}

        if not isinstance(target, Mapping) or set(target) != fields:
            raise ContractError(
                "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                "invalid signed circuit breaker target",
            )

        if expected is not None:
            if not isinstance(expected, Mapping) or set(expected) != fields:
                raise ContractError(
                    "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                    "invalid expected circuit breaker state",
                )

            expected = strict_json(canonical_json(dict(expected)))

        target = strict_json(canonical_json(dict(target)))

        if type(target["version"]) is not int or target["version"] < 1:
            raise ContractError(
                "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                "invalid circuit breaker version",
            )

        if not self._m1_hash(target["digest"]):
            raise ContractError(
                "M1_CIRCUIT_BREAKER_DIGEST_INVALID",
                "invalid circuit breaker digest",
            )

        payload = target["payload"]

        required = {
            "domain", "state", "version", "changed_at",
            "expires_at", "previous_digest", "reason",
            "signatures",
        }

        if (
            not isinstance(payload, dict)
            or set(payload) != required
            or payload["domain"] != "thronos/m1/circuit-breaker/v1"
            or type(payload["version"]) is not int
            or payload["version"] != target["version"]
            or not isinstance(payload["signatures"], list)
        ):
            raise ContractError(
                "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                "invalid signed circuit breaker payload",
            )

        for item in payload["signatures"]:
            if (
                not isinstance(item, dict)
                or set(item) != {"key_id", "signature_b64"}
                or not isinstance(item["key_id"], str)
                or not isinstance(item["signature_b64"], str)
            ):
                raise ContractError(
                    "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                    "invalid governance signature record",
                )

        if not isinstance(signed_manifest, Mapping):
            raise ContractError(
                "M1_SIGNED_MANIFEST_REQUIRED",
                "signed registry manifest required",
            )

        signed_manifest = strict_json(
            canonical_json(dict(signed_manifest))
        )

        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")

            try:
                current_registry = self.m1_read_registry_state()

                if current_registry is None:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_REGISTRY_REQUIRED",
                        "current witness registry is required",
                    )

                now = int(time.time())

                try:
                    registry = EvidenceTrustRegistry.from_signed_manifest(
                        signed_manifest,
                        root_public_key_b64=root_public_key_b64,
                        pinned_root_fingerprint=pinned_root_fingerprint,
                        now=now,
                        minimum_revision=current_registry["revision"],
                        expected_previous_digest=current_registry["previous_digest"],
                    )

                    registry.require_current(now=now)

                except M1Error as exc:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_REGISTRY_REJECTED",
                        "independent registry verification failed",
                    ) from exc

                verified_registry = {
                    "revision": registry.revision,
                    "digest": registry.manifest_digest,
                    "root_fingerprint": registry.root_fingerprint,
                    "previous_digest": registry.previous_digest,
                }

                if verified_registry != current_registry:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_REGISTRY_MISMATCH",
                        "manifest differs from current witness registry",
                    )

                try:
                    breaker = CircuitBreakerState(
                        state=payload["state"],
                        version=payload["version"],
                        changed_at=payload["changed_at"],
                        expires_at=payload["expires_at"],
                        previous_digest=payload["previous_digest"],
                        reason=payload["reason"],
                        signatures=tuple(payload["signatures"]),
                    )

                    verified_digest = registry.verify_circuit_breaker(
                        breaker,
                        now=now,
                    )

                except (M1Error, TypeError, ValueError) as exc:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_SIGNATURE_REJECTED",
                        "independent governance verification failed",
                    ) from exc

                verified_target = {
                    "version": breaker.version,
                    "digest": verified_digest,
                    "payload": breaker.as_record(),
                }

                if verified_target != target:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_TARGET_MISMATCH",
                        "verified breaker differs from CAS target",
                    )

                ok = self._m1_circuit_breaker_cas_locked(
                    expected,
                    verified_target,
                )

                if not ok:
                    self.db.execute("ROLLBACK")
                    return False

                commit_now = int(time.time())

                if not registry.not_before <= commit_now < registry.expires_at:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_REGISTRY_EXPIRED",
                        "registry validity changed before commit",
                    )

                if not breaker.changed_at <= commit_now < breaker.expires_at:
                    raise ContractError(
                        "M1_CIRCUIT_BREAKER_EXPIRED_BEFORE_COMMIT",
                        "circuit breaker validity changed before commit",
                    )

                self.db.execute("COMMIT")
                return True

            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def _m1_circuit_breaker_cas_locked(self, expected, target):
        if not self.db.in_transaction:
            raise RuntimeError("M1 circuit breaker transaction required")

        payload = dict(target["payload"])

        current = self.m1_read_circuit_breaker()
        if current == target:
            return True
        if current != (dict(expected) if expected is not None else None):
            return False
        if current is None:
            valid = target["version"] == 1 and payload["previous_digest"] == "0" * 64
        else:
            valid = (target["version"] == current["version"] + 1
                     and payload["previous_digest"] == current["digest"])
        if not valid:
            raise ContractError("M1_CIRCUIT_BREAKER_SEQUENCE_INVALID", "M1 circuit breaker must advance monotonically")
        encoded = canonical_json(payload).decode("ascii")
        self.db.execute("INSERT INTO m1_circuit_breaker_state VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,digest=excluded.digest,payload_json=excluded.payload_json",
                        (target["version"], target["digest"], encoded))
        return True


def read_checkpoint_readonly(path: str | Path) -> dict[str, Any]:
    """Read an existing Windows witness checkpoint without creating or changing state."""
    witness_path = Path(path)
    if not witness_path.is_file():
        raise ContractError("WITNESS_DATABASE_MISSING", "pinned independent witness database is missing")
    uri = witness_path.resolve().as_uri() + "?mode=ro"
    try:
        db = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = db.execute("SELECT payload_json FROM witness_state WHERE id=1").fetchone()
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise ContractError("WITNESS_READ_FAILED", "pinned witness checkpoint could not be read without writes") from exc
    if row is None:
        raise ContractError("WITNESS_NOT_INITIALIZED", "independent witness checkpoint is missing")
    checkpoint = strict_json(row[0])
    if not isinstance(checkpoint, dict):
        raise ContractError("WITNESS_RESPONSE_INVALID", "independent witness checkpoint is not an object")
    return checkpoint


def build_genesis(authority_id: str, epoch: int = 1) -> dict[str, Any]:
    if epoch != 1:
        raise ContractError("WITNESS_BOOTSTRAP_EPOCH_FORBIDDEN", "only epoch 1 may be initialized; later epochs require a signed rotation certificate")
    if authority_id == "thronos-earn-regtest-v0550-fresh":
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_REQUIRED", "v0550 fresh genesis requires the dual-signed bootstrap ceremony")
    previous = "sha256:" + "0" * 64
    body = {"profile": WITNESS_PROFILE, "authority_id": authority_id, "epoch": epoch,
            "sequence": 0, "previous_checkpoint_hash": previous, "checkpoint_hash": previous,
            "event_id": "genesis", "journal_hash": previous, "status": "initialized"}
    return body


def build_witness_server(database: str, host: str, port: int, cert: str, key: str, client_ca: str,
                         expected_client_cn: str = "thronos-regtest-signer", *,
                         expected_m1_client_cn: str = "thronos-m1-evidence-monitor",
                         expected_m1_client_sha256: str | None = None,
                         m1_root_public_key_b64: str | None = None,
                         m1_root_fingerprint: str | None = None,
                         m1_policy_path: str | None = None,
                         m1_policy_fingerprint: str | None = None,
                         expected_m2_client_cn: str = "thronos-m2-admission-reader",
                         expected_m2_client_sha256: str | None = None) -> ThreadingHTTPServer:
    import base64
    import binascii

    m1_root_public = None
    m1_root_pin = None

    if m1_root_public_key_b64 is not None or m1_root_fingerprint is not None:
        if not isinstance(m1_root_public_key_b64, str) or not isinstance(m1_root_fingerprint, str):
            raise ContractError("M1_ROOT_CONFIG_INCOMPLETE", "both independent root key and fingerprint are required")

        try:
            m1_root_public = base64.b64decode(m1_root_public_key_b64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ContractError("M1_ROOT_ENCODING_INVALID", "invalid governance root encoding") from exc

        m1_root_pin = m1_root_fingerprint.lower().removeprefix("sha256:")

        if len(m1_root_pin) != 64 or any(c not in "0123456789abcdef" for c in m1_root_pin):
            raise ContractError("M1_ROOT_PIN_INVALID", "invalid governance root fingerprint")

        if len(m1_root_public) != 32:
            raise ContractError("M1_ROOT_KEY_INVALID", "governance root must be a 32-byte Ed25519 public key")

        if hashlib.sha256(m1_root_public).hexdigest() != m1_root_pin:
            raise ContractError("M1_ROOT_PIN_MISMATCH", "independent governance root pin mismatch")


    m1_policy_provider = None

    if m1_policy_path is not None or m1_policy_fingerprint is not None:
        from services.settlement_intent_m1 import (
            load_local_pinned_settlement_policy,
            M1Error,
        )

        if m1_policy_path is None or m1_policy_fingerprint is None:
            raise ContractError(
                "M1_POLICY_CONFIG_INCOMPLETE",
                "both independent policy path and pin are required",
            )

        if host not in ("127.0.0.1", "::1"):
            raise ContractError(
                "M1_STAGING_LOOPBACK_REQUIRED",
                "independent verification staging is loopback-only",
            )

        if m1_root_public is None or m1_root_pin is None:
            raise ContractError(
                "M1_ROOT_CONFIG_REQUIRED",
                "independent governance root required",
            )

        if (
            not isinstance(expected_m1_client_sha256, str)
            or len(expected_m1_client_sha256) != 64
            or any(
                char not in "0123456789abcdef"
                for char in expected_m1_client_sha256
            )
        ):
            raise ContractError(
                "M1_CLIENT_PIN_REQUIRED",
                "canonical M1 client certificate pin required",
            )

        try:
            m1_policy_provider = load_local_pinned_settlement_policy(
                m1_policy_path,
                independently_pinned_fingerprint=m1_policy_fingerprint,
            )
        except M1Error as exc:
            raise ContractError(
                "M1_POLICY_PROVISIONING_REJECTED",
                exc.code,
            ) from exc

    if expected_m2_client_sha256 is not None:
        if (m1_policy_provider is None
                or not SQLiteWitness._m1_hash(expected_m2_client_sha256)
                or expected_m2_client_sha256 == expected_m1_client_sha256
                or type(expected_m2_client_cn) is not str
                or not expected_m2_client_cn
                or expected_m2_client_cn in (expected_client_cn, expected_m1_client_cn)):
            raise ContractError("M2_READER_CONFIG_INVALID", "dedicated M2 read-only certificate identity required")

    store = SQLiteWitness(database)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Never log URL paths, request bodies, or certificate material.
            print("witness", self.command, self.address_string())
        def _write(self, status: int, payload: Mapping[str, Any]) -> None:
            data = canonical_json(dict(payload)); self.send_response(status)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def _m2_certificate(self) -> bool:
            cert_der = self.connection.getpeercert(binary_form=True)
            return bool(expected_m2_client_sha256 and cert_der
                        and hashlib.sha256(cert_der).hexdigest() == expected_m2_client_sha256)
        def _authorized_m2_client(self) -> bool:
            if self.connection.version() != "TLSv1.3" or not self._m2_certificate():
                return False
            subject = self.connection.getpeercert().get("subject", ())
            names = [value for group in subject for name, value in group if name == "commonName"]
            return names == [expected_m2_client_cn]
        def _authorized_client(self) -> bool:
            if self._m2_certificate(): return False
            cert_info = self.connection.getpeercert()
            common_names = [value for group in cert_info.get("subject", ()) for name, value in group if name == "commonName"]
            return expected_client_cn in common_names
        def _authorized_m1_client(self) -> bool:
            if self._m2_certificate(): return False
            if self.connection.version() != "TLSv1.3":
                return False
            cert_info = self.connection.getpeercert()
            common_names = [value for group in cert_info.get("subject", ()) for name, value in group if name == "commonName"]
            cert_der = self.connection.getpeercert(binary_form=True)
            fingerprint = hashlib.sha256(cert_der).hexdigest() if cert_der else ""
            return (expected_m1_client_sha256 is not None
                    and expected_m1_client_cn in common_names
                    and fingerprint == expected_m1_client_sha256.lower().removeprefix("sha256:"))
        def _body(self, maximum: int = 1_048_576) -> dict[str, Any]:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > maximum:
                raise ContractError("REQUEST_SIZE_INVALID", "witness request body size invalid")
            payload = strict_json(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ContractError("INVALID_REQUEST", "witness request must be a JSON object")
            return payload
        def do_GET(self) -> None:
            if self.path.startswith("/m1/"):
                if not self._authorized_m1_client(): self._write(403, {"ok": False, "code": "M1_CLIENT_IDENTITY_INVALID"}); return
                if self.path == "/m1/v1/evidence":
                    checkpoints = store.m1_read_checkpoints()
                    self._write(200, {"ok": True, "checkpoints": checkpoints}); return
                if self.path == "/m1/v1/registry":
                    self._write(200, {"ok": True, "state": store.m1_read_registry_state()}); return
                if self.path == "/m1/v1/circuit-breaker":
                    self._write(200, {"ok": True, "state": store.m1_read_circuit_breaker()}); return
                self._write(404, {"ok": False}); return
            if not self._authorized_client(): self._write(403, {"ok": False, "code": "CLIENT_IDENTITY_INVALID"}); return
            if self.path != "/v1/checkpoint": self._write(404, {"ok": False}); return
            try:
                checkpoint = store.read()
            except ContractError as exc:
                if exc.code != "WITNESS_NOT_INITIALIZED": raise
                self._write(200, {"ok": True, "state": "uninitialized", "checkpoint": None})
                return
            self._write(200, {"ok": True, "state": "initialized", "checkpoint": checkpoint})
        def do_POST(self) -> None:
            try:
                if self.path == "/m2/v1/committed-admission":
                    if not self._authorized_m2_client() or m1_policy_provider is None:
                        self._write(403, {"ok": False, "code": "M2_READER_IDENTITY_INVALID"}); return
                    query = self._body(4096)
                    if set(query) != {"proposal_hash", "request_digest", "nonce"}:
                        self._write(400, {"ok": False, "code": "M2_ADMISSION_QUERY_INVALID"}); return
                    result = store.m1_read_current_committed_proposal(
                        **query, policy_provider=m1_policy_provider,
                        root_public_key_b64=m1_root_public_key_b64, pinned_root_fingerprint=m1_root_pin,
                    )
                    self._write(200, {"ok": True, "admission": result}); return
                if self.path.startswith("/m1/"):
                    if not self._authorized_m1_client(): self._write(403, {"ok": False, "code": "M1_CLIENT_IDENTITY_INVALID"}); return
                    payload = self._body()

                    if self.path == "/m1/v3/evidence/commit":

                        if m1_policy_provider is None:
                            self._write(403, {
                                "ok": False,
                                "code": "M1_POLICY_NOT_CONFIGURED",
                            })
                            return

                        required = {
                            "request_version",
                            "policy_identity",
                            "proposal_hash",
                            "proposal_payload",
                            "signed_envelopes",
                            "signed_manifest",
                            "signed_breaker",
                            "expected",
                            "target",
                        }

                        if (
                            set(payload) != required
                            or type(payload["request_version"]) is not int
                            or payload["request_version"] != 3
                        ):
                            self._write(400, {
                                "ok": False,
                                "code": "M1_COMMIT_REQUEST_INVALID",
                            })
                            return

                        receipt = (
                            store.m1_commit_control_bound_evidence_batch(
                                **payload,
                                root_public_key_b64=m1_root_public_key_b64,
                                pinned_root_fingerprint=m1_root_pin,
                                policy_provider=m1_policy_provider,
                            )
                        )

                        self._write(200, {
                            "ok": True,
                            "committed": True,
                            "request_version": 3,
                            "policy_fingerprint": (
                                m1_policy_provider.fingerprint
                            ),
                            "receipt": receipt,
                            "authorization_grant": None,
                            "reservation": None,
                            "execution": None,
                        })

                        return

                    if self.path == "/m1/v3/evidence/verify":
                        if m1_policy_provider is None:
                            self._write(403, {
                                "ok": False,
                                "code": "M1_POLICY_NOT_CONFIGURED",
                            })
                            return

                        required = {
                            "policy_identity",
                            "proposal_hash",
                            "proposal_payload",
                            "signed_envelopes",
                            "signed_manifest",
                            "signed_breaker",
                        }

                        if set(payload) != required:
                            self._write(400, {
                                "ok": False,
                                "code": "M1_VERIFICATION_REQUEST_INVALID",
                            })
                            return

                        import time

                        from services.settlement_intent_m1 import (
                            IndependentSettlementEvidenceVerifier,
                            M1Error,
                        )

                        with store.lock:
                            if store.db.in_transaction:
                                raise ContractError(
                                    "M1_TRANSACTION_CONFLICT",
                                    "unexpected existing transaction",
                                )

                            store.db.execute("BEGIN IMMEDIATE")

                            try:
                                registry, breaker = (
                                    store._m1_verify_evidence_commit_controls_locked(
                                        proposal_payload=payload["proposal_payload"],
                                        signed_manifest=payload["signed_manifest"],
                                        signed_breaker=payload["signed_breaker"],
                                        root_public_key_b64=m1_root_public_key_b64,
                                        pinned_root_fingerprint=m1_root_pin,
                                    )
                                )

                                checkpoints = (
                                    store._m1_verify_global_evidence_history_locked()
                                )

                                verifier = IndependentSettlementEvidenceVerifier(
                                    m1_policy_provider,
                                    payload["policy_identity"],
                                )

                                verified = verifier.verify(
                                    proposal_hash=payload["proposal_hash"],
                                    proposal_payload=payload["proposal_payload"],
                                    signed_envelopes=payload["signed_envelopes"],
                                    current_checkpoints=checkpoints,
                                    registry=registry,
                                    breaker=breaker,
                                    now=int(time.time()),
                                )

                            except M1Error as exc:
                                raise ContractError(
                                    "M1_INDEPENDENT_VERIFICATION_REJECTED",
                                    exc.code,
                                ) from exc

                            finally:
                                if store.db.in_transaction:
                                    store.db.execute("ROLLBACK")

                        self._write(200, {
                            "ok": True,
                            "verification": verified,
                        })
                        return

                    if self.path == "/m1/v1/evidence":
                        if m1_policy_provider is not None:
                            self._write(403, {
                                "ok": False,
                                "code": "M1_LEGACY_EVIDENCE_WRITE_DISABLED",
                            })
                            return

                        ok = store.m1_compare_and_advance_batch(payload["expected"], payload["target"], proposal_hash=payload["proposal_hash"])
                        self._write(200 if ok else 409, {"ok": ok, "checkpoints": store.m1_read_checkpoints()}); return
                    if self.path == "/m1/v1/registry":
                        self._write(403, {"ok": False, "code": "M1_UNSIGNED_REGISTRY_WRITE_FORBIDDEN"}); return

                    if self.path == "/m1/v2/registry":
                        if m1_root_public is None or m1_root_pin is None:
                            self._write(403, {"ok": False, "code": "M1_ROOT_NOT_CONFIGURED"}); return

                        if set(payload) != {"expected", "target", "signed_manifest"}:
                            self._write(400, {"ok": False, "code": "M1_REGISTRY_REQUEST_INVALID"}); return

                        ok = store.m1_compare_and_set_signed_registry(
                            payload["expected"],
                            payload["target"],
                            signed_manifest=payload["signed_manifest"],
                            root_public_key_b64=m1_root_public_key_b64,
                            pinned_root_fingerprint=m1_root_pin,
                        )

                        if not ok:
                            self._write(409, {"ok": False, "code": "M1_REGISTRY_CAS_CONFLICT"}); return

                        self._write(200, {"ok": True, "manifest_verified": True}); return
                    if self.path == "/m1/v1/circuit-breaker":
                        self._write(403, {
                            "ok": False,
                            "code": "M1_SIGNED_CIRCUIT_BREAKER_REQUIRED",
                        })
                        return

                    if self.path == "/m1/v2/circuit-breaker":

                        if m1_root_public_key_b64 is None or m1_root_pin is None:
                            self._write(403, {
                                "ok": False,
                                "code": "M1_ROOT_CONFIG_REQUIRED",
                            })
                            return

                        if set(payload) != {
                            "expected", "target", "signed_manifest",
                        }:
                            self._write(400, {
                                "ok": False,
                                "code": "M1_CIRCUIT_BREAKER_REQUEST_INVALID",
                            })
                            return

                        if not isinstance(payload["signed_manifest"], dict):
                            self._write(400, {
                                "ok": False,
                                "code": "M1_SIGNED_MANIFEST_REQUIRED",
                            })
                            return

                        ok = store.m1_compare_and_set_signed_circuit_breaker(
                            payload["expected"],
                            payload["target"],
                            signed_manifest=payload["signed_manifest"],
                            root_public_key_b64=m1_root_public_key_b64,
                            pinned_root_fingerprint=m1_root_pin,
                        )

                        if ok is not True:
                            self._write(409, {
                                "ok": False,
                                "code": "M1_CIRCUIT_BREAKER_CAS_CONFLICT",
                            })
                            return

                        self._write(200, {
                            "ok": True,
                            "breaker_verified": True,
                        })
                        return
                    self._write(404, {"ok": False}); return
                if m1_policy_provider is not None:
                    self._write(403, {
                        "ok": False,
                        "code": "M1_STAGING_EXECUTION_WRITE_DISABLED",
                    })
                    return
                if not self._authorized_client(): self._write(403, {"ok": False, "code": "CLIENT_IDENTITY_INVALID"}); return
                if self.path != "/v1/checkpoint": self._write(404, {"ok": False}); return
                payload = self._body(65536)
                checkpoint = store.compare_and_set(payload["expected"], payload["checkpoint"])
                self._write(200, {"ok": True, "checkpoint": checkpoint})
            except ContractError as exc:
                self._write(409, {"ok": False, "code": exc.code})
            except Exception:
                self._write(400, {"ok": False, "code": "INVALID_REQUEST"})
    class ManagedWitnessServer(ThreadingHTTPServer):
        daemon_threads = False
        block_on_close = True

        def server_close(self) -> None:
            super().server_close()
            with store.lock:
                store.db.close()

    server = ManagedWitnessServer((host, port), Handler)
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(certfile=cert, keyfile=key); tls.load_verify_locations(cafile=client_ca); tls.verify_mode = ssl.CERT_REQUIRED
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    return server


def serve_witness(database: str, host: str, port: int, cert: str, key: str, client_ca: str,
                  expected_client_cn: str = "thronos-regtest-signer", *,
                  expected_m1_client_cn: str = "thronos-m1-evidence-monitor",
                  expected_m1_client_sha256: str | None = None,
                  m1_root_public_key_b64: str | None = None,
                  m1_root_fingerprint: str | None = None,
                         m1_policy_path: str | None = None,
                         m1_policy_fingerprint: str | None = None,
                  expected_m2_client_cn: str = "thronos-m2-admission-reader",
                  expected_m2_client_sha256: str | None = None) -> None:
    server = build_witness_server(
        database, host, port, cert, key, client_ca,
        expected_client_cn=expected_client_cn,
        expected_m1_client_cn=expected_m1_client_cn,
        expected_m1_client_sha256=expected_m1_client_sha256,
        m1_root_public_key_b64=m1_root_public_key_b64,
        m1_root_fingerprint=m1_root_fingerprint,
        m1_policy_path=m1_policy_path,
        m1_policy_fingerprint=m1_policy_fingerprint,
        expected_m2_client_cn=expected_m2_client_cn,
        expected_m2_client_sha256=expected_m2_client_sha256,
    )
    server.serve_forever()
