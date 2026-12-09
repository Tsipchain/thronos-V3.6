"""Durable reservation, one-time signing claim, receipts and idempotent events."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping

from .protocol import verify_bundle, verify_settlement_event, verify_signed_receipt
from .security import ContractError, JOURNAL_CHECKPOINT_DOMAIN, canonical_json, digest_object
from .witness import CheckpointWitness, build_genesis

JOURNAL_DOMAIN = JOURNAL_CHECKPOINT_DOMAIN
_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.RLock] = {}
_PROCESS_LOCK_DEPTH = threading.local()


class DurableJournal:
    def __init__(self, path: str | Path, artifact_dir: str | Path, witness: CheckpointWitness, *, authority_id: str, epoch: int = 1, bootstrap: bool = False, recovery_only: bool = False, registry: Mapping[str, Any] | None = None, bootstrap_authorization: Mapping[str, Any] | None = None):
        self.path, self.anchor_path = Path(path), Path(str(path) + ".anchor.json")
        self.artifact_dir = Path(artifact_dir)
        self.witness, self.authority_id, self.epoch = witness, authority_id, epoch
        self.registry, self.bootstrap_authorization = registry, bootstrap_authorization
        self.recovery_only = recovery_only
        self.lock = threading.RLock()
        from .bootstrap import FRESH_AUTHORITY_ID
        self.fresh_domain = authority_id == FRESH_AUTHORITY_ID
        if self.fresh_domain and epoch != 1:
            raise ContractError("JOURNAL_BOOTSTRAP_EPOCH_FORBIDDEN", "fresh v0550 genesis is a distinct epoch-1 domain")
        if bootstrap and self.fresh_domain:
            if registry is None or bootstrap_authorization is None:
                raise ContractError("FRESH_GENESIS_AUTHORIZATION_REQUIRED", "fresh v0550 journal bootstrap needs the pinned registry and dual-signed approval")
            if any(path.exists() for path in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm"), self.anchor_path)) or self.artifact_dir.exists():
                raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "fresh bootstrap requires absent journal, sidecars, anchor and signed-artifact directory")
            from .bootstrap import fresh_genesis_checkpoint
            fresh_genesis_checkpoint(bootstrap_authorization, registry, allow_expired=True)
        elif bootstrap_authorization is not None:
            raise ContractError("FRESH_GENESIS_AUTHORIZATION_SCOPE_INVALID", "bootstrap authorization is accepted only for the fresh v0550 domain")
        if self.fresh_domain and not bootstrap and not self.path.exists():
            raise ContractError("JOURNAL_NOT_INITIALIZED", "fresh v0550 journal requires its explicit authorized genesis bootstrap")
        # A journal constructor also checks DB/anchor consistency. It must take
        # the same cross-process lock as reserve and signing-claim commits, or
        # a newly starting process can inspect the intentional DB-commit to
        # witness/anchor-CAS interval and mistake it for rollback.
        with self.lock, self._exclusive_process_lock():
            self.path.parent.mkdir(parents=True, exist_ok=True); self.artifact_dir.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.path.parent, 0o700); os.chmod(self.artifact_dir, 0o700)
            self.db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL"); self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA foreign_keys=ON"); self.db.execute("PRAGMA busy_timeout=30000")
            state = self.db.execute("SELECT * FROM state WHERE id=1").fetchone() if self._has_state_table() else None
            if state is None:
                if not bootstrap:
                    self.db.close(); raise ContractError("JOURNAL_NOT_INITIALIZED", "journal requires explicit bootstrap")
                if epoch != 1:
                    self.db.close(); raise ContractError("JOURNAL_BOOTSTRAP_EPOCH_FORBIDDEN", "a journal may only be bootstrapped at epoch 1; later epochs require a signed rotation")
                self._create()
                local = self.checkpoint()
                remote = self.witness.read()
                if remote != local:
                    self.db.close(); raise ContractError("WITNESS_GENESIS_MISMATCH", "independent witness must be initialized with the same offline genesis")
                self._write_anchor(local)
                if self.fresh_domain:
                    self._bind_fresh_journal_checkpoint(allow_committed_recovery=False)
            elif self.fresh_domain and not self._has_genesis_identity_table():
                self.db.close(); raise ContractError("FRESH_GENESIS_IDENTITY_MISSING", "fresh-domain journal lacks its durable genesis identity record")
            if not self.recovery_only:
                self._validate_local()
                if self.fresh_domain:
                    local = self.checkpoint()
                    if local.get("sequence") == 0 and local.get("genesis_profile"):
                        self._bind_fresh_journal_checkpoint(allow_committed_recovery=True)

    def _has_state_table(self) -> bool:
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'").fetchone())

    def _has_genesis_identity_table(self) -> bool:
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='genesis_identity'").fetchone())

    def _create(self) -> None:
        if self.fresh_domain:
            from .bootstrap import fresh_genesis_checkpoint
            genesis = fresh_genesis_checkpoint(self.bootstrap_authorization, self.registry, allow_expired=True)
        else:
            genesis = build_genesis(self.authority_id, self.epoch)
        self.db.executescript("""
          CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), authority_id TEXT NOT NULL, epoch INTEGER NOT NULL,
            sequence INTEGER NOT NULL, checkpoint_hash TEXT NOT NULL, previous_checkpoint_hash TEXT NOT NULL,
            journal_hash TEXT NOT NULL, event_id TEXT NOT NULL, status TEXT NOT NULL);
          CREATE TABLE reservations (authorization_ref TEXT PRIMARY KEY, binding_hash TEXT NOT NULL UNIQUE,
            grant_hash TEXT NOT NULL UNIQUE, outpoint_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
            intent_json TEXT NOT NULL, bundle_json TEXT NOT NULL, signing_stage_path TEXT, signing_stage_sha256 TEXT,
            raw_tx_path TEXT, receipt_json TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, revoked_reason TEXT);
          CREATE TABLE requests (request_id TEXT PRIMARY KEY, operation TEXT NOT NULL, request_hash TEXT NOT NULL, result_json TEXT NOT NULL);
          CREATE TABLE events (event_id TEXT PRIMARY KEY, authorization_ref TEXT NOT NULL, event_state TEXT NOT NULL,
            event_version INTEGER NOT NULL, event_hash TEXT NOT NULL UNIQUE, event_json TEXT NOT NULL,
            UNIQUE(authorization_ref,event_version), FOREIGN KEY(authorization_ref) REFERENCES reservations(authorization_ref));
          CREATE TABLE checkpoints (sequence INTEGER PRIMARY KEY, checkpoint_hash TEXT NOT NULL UNIQUE,
            previous_checkpoint_hash TEXT NOT NULL, event_id TEXT NOT NULL, journal_hash TEXT NOT NULL, status TEXT NOT NULL);
        """)
        if self.fresh_domain:
            self.db.execute("CREATE TABLE genesis_identity (id INTEGER PRIMARY KEY CHECK(id=1), genesis_profile TEXT NOT NULL, genesis_id TEXT NOT NULL UNIQUE, authority_domain_id TEXT NOT NULL, registry_sha256 TEXT NOT NULL, bootstrap_authorization_hash TEXT NOT NULL UNIQUE, authorization_json TEXT NOT NULL)")
            self.db.execute("INSERT INTO genesis_identity VALUES(1,?,?,?,?,?,?)", (
                genesis["genesis_profile"], genesis["genesis_id"], genesis["authority_domain_id"],
                genesis["registry_sha256"], genesis["bootstrap_authorization_hash"],
                json.dumps(dict(self.bootstrap_authorization), sort_keys=True, separators=(",", ":"))))
        self.db.execute("INSERT INTO state VALUES(1,?,?,?,?,?,?,?,?)", (self.authority_id, self.epoch, 0, genesis["checkpoint_hash"], genesis["previous_checkpoint_hash"], genesis["journal_hash"], genesis["event_id"], genesis["status"]))
        self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", (0, genesis["checkpoint_hash"], genesis["previous_checkpoint_hash"], genesis["event_id"], genesis["journal_hash"], genesis["status"]))

    def _state(self) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM state WHERE id=1").fetchone()
        if row is None:
            raise ContractError("JOURNAL_INVALID", "journal state row is missing")
        return dict(row)

    def _assert_not_rotation_quiesced(self) -> None:
        state = self._state()
        if state["epoch"] == 1 and state["status"] == "rotation_quiesced":
            raise ContractError("AUTHORITY_ROTATION_QUIESCED", "execution is frozen until the certified epoch migration completes")

    def checkpoint(self) -> dict[str, Any]:
        state = self._state()
        checkpoint = {"profile": "thronos-independent-regtest-rollback-witness-v0.5.4.8",
                "authority_id": state["authority_id"], "epoch": state["epoch"], "sequence": state["sequence"],
                "checkpoint_hash": state["checkpoint_hash"], "previous_checkpoint_hash": state["previous_checkpoint_hash"],
                "event_id": state["event_id"], "journal_hash": state["journal_hash"], "status": state["status"]}
        if self._has_genesis_identity_table():
            row = self.db.execute("SELECT genesis_profile,genesis_id,authority_domain_id,registry_sha256,bootstrap_authorization_hash FROM genesis_identity WHERE id=1").fetchone()
            if row is None:
                raise ContractError("FRESH_GENESIS_IDENTITY_MISSING", "fresh-domain journal genesis identity row is missing")
            checkpoint.update(dict(row))
        return checkpoint

    def _write_anchor(self, checkpoint: Mapping[str, Any]) -> None:
        self.anchor_path.parent.mkdir(parents=True, exist_ok=True)
        anchor_keys = ["authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash"]
        anchor_keys.extend(key for key in ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash") if key in checkpoint)
        fields = {k: checkpoint[k] for k in anchor_keys}
        fd, temp = tempfile.mkstemp(prefix=self.anchor_path.name + ".", dir=str(self.anchor_path.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(canonical_json(fields)); handle.flush(); os.fsync(handle.fileno())
            for attempt in range(6):
                try:
                    os.replace(temp, self.anchor_path)
                    break
                except PermissionError:
                    # Windows scanners and concurrent readers can briefly hold
                    # the destination open. Keep the durable temp file and retry
                    # without weakening the checkpoint CAS or suppressing error.
                    if os.name != "nt" or attempt == 5:
                        raise
                    time.sleep(0.02 * (2 ** attempt))
            if os.name != "nt":
                dfd = os.open(self.anchor_path.parent, os.O_RDONLY)
                try: os.fsync(dfd)
                finally: os.close(dfd)
        finally:
            if os.path.exists(temp): os.unlink(temp)

    def _validate_local(self) -> None:
        state = self._state()
        if state["authority_id"] != self.authority_id or state["epoch"] != self.epoch:
            raise ContractError("AUTHORITY_DOMAIN_MISMATCH", "configured authority domain and epoch differ from durable journal state")
        has_genesis = self._has_genesis_identity_table()
        if self.fresh_domain != has_genesis:
            raise ContractError("FRESH_GENESIS_IDENTITY_MISSING", "fresh genesis state marker does not match configured authority domain")
        if has_genesis:
            if self.registry is None:
                raise ContractError("FRESH_GENESIS_REGISTRY_REQUIRED", "fresh-domain journal verification requires the installed pinned registry")
            record = self.db.execute("SELECT * FROM genesis_identity WHERE id=1").fetchone()
            if record is None:
                raise ContractError("FRESH_GENESIS_IDENTITY_MISSING", "fresh-domain journal identity row is missing")
            authorization = json.loads(record["authorization_json"])
            from .bootstrap import fresh_genesis_checkpoint, verify_fresh_genesis_authorization
            verify_fresh_genesis_authorization(authorization, self.registry, allow_expired=True)
            self.bootstrap_authorization = authorization
            genesis = fresh_genesis_checkpoint(authorization, self.registry, allow_expired=True)
            if any(record[key] != genesis[key] for key in ("genesis_profile", "genesis_id", "authority_domain_id", "registry_sha256", "bootstrap_authorization_hash")):
                raise ContractError("FRESH_GENESIS_IDENTITY_MISMATCH", "journal genesis metadata differs from its stored dual-signed authorization")
        try:
            anchor = json.loads(self.anchor_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ContractError("LOCAL_ANCHOR_MISSING_OR_INVALID", "local checkpoint anchor is missing or unreadable") from exc
        expected_anchor = {field: state[field] for field in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
        if has_genesis:
            cp = self.checkpoint()
            expected_anchor.update({key: cp[key] for key in ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash")})
        if anchor != expected_anchor:
            raise ContractError("LOCAL_ROLLBACK_OR_CRASH_DIVERGENCE", "journal and local durable anchor differ; hold for recovery")

    def _bind_fresh_journal_checkpoint(self, *, allow_committed_recovery: bool) -> dict[str, Any]:
        """Consume the genesis checkpoint once; finish only the exact crash window."""
        from .bootstrap import fresh_genesis_checkpoint, fresh_journal_bound_checkpoint
        if self.registry is None:
            raise ContractError("FRESH_GENESIS_REGISTRY_REQUIRED", "fresh journal binding requires the pinned v0550 registry")
        record = self.db.execute("SELECT authorization_json FROM genesis_identity WHERE id=1").fetchone()
        if record is None:
            raise ContractError("FRESH_GENESIS_IDENTITY_MISSING", "fresh journal lacks its immutable bootstrap authorization")
        authorization = json.loads(record["authorization_json"])
        genesis = fresh_genesis_checkpoint(authorization, self.registry, allow_expired=True)
        target = fresh_journal_bound_checkpoint(genesis)
        local = self.checkpoint()
        if local == target:
            if self.witness.read() != target:
                raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "fresh journal binding differs from the independent witness")
            return target
        if local != genesis:
            raise ContractError("FRESH_GENESIS_BINDING_STATE_INVALID", "journal is neither the signed genesis nor its one-time bound checkpoint")
        remote = self.witness.read()
        if remote == genesis:
            self.witness.compare_and_set(genesis, target)
        elif not (allow_committed_recovery and remote == target):
            raise ContractError("FRESH_GENESIS_BINDING_DIVERGENCE", "witness is neither the authorized genesis nor its exact one-time binding checkpoint")
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if self.checkpoint() != genesis:
                    raise ContractError("FRESH_GENESIS_BINDING_STATE_INVALID", "journal changed while binding the fresh genesis")
                self._write_state_checkpoint(target)
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self._write_anchor(target)
        return target

    def assert_synchronized(self) -> dict[str, Any]:
        if self.recovery_only:
            raise ContractError("RECOVERY_ONLY_HANDLE", "recovery-only journal handle cannot perform execution operations")
        with self.lock, self._exclusive_process_lock():
            self._validate_local()
            local, remote = self.checkpoint(), self.witness.read()
            if remote != local:
                raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "journal and independent witness differ; execution is held")
            return local

    def recover_local_anchor(self) -> dict[str, Any]:
        """Explicit crash recovery only if DB and independent witness agree exactly."""
        with self.lock, self._exclusive_process_lock():
            local, remote = self.checkpoint(), self.witness.read()
            if remote != local:
                raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "cannot repair anchor from a mismatched witness")
            self._write_anchor(local)
            self._validate_local()
            return local

    def _ensure_local_anchor(self) -> dict[str, Any]:
        """Validate the normal fast path; replace an anchor only after an exact witness match."""
        local, remote = self.checkpoint(), self.witness.read()
        if remote != local:
            raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "cannot validate or repair anchor from a mismatched witness")
        try:
            self._validate_local()
        except ContractError as exc:
            if exc.code not in {"LOCAL_ANCHOR_MISSING_OR_INVALID", "LOCAL_ROLLBACK_OR_CRASH_DIVERGENCE"}:
                raise
            return self.recover_local_anchor()
        return local

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def _exclusive_process_lock(self):
        """Serialize journal-to-witness critical sections across processes.

        SQLite serializes the journal transaction, but the paired witness CAS
        and anchor replacement happen after that transaction. The OS lock keeps
        another process from validating a transient DB/anchor split in between.
        """
        lock_path = Path(str(self.path) + ".operation.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        key = str(lock_path.resolve())
        with _PROCESS_LOCKS_GUARD:
            process_lock = _PROCESS_LOCKS.setdefault(key, threading.RLock())
        with process_lock:
            depths = getattr(_PROCESS_LOCK_DEPTH, "values", None)
            if depths is None:
                depths = {}
                _PROCESS_LOCK_DEPTH.values = depths
            if depths.get(key, 0):
                depths[key] += 1
                try:
                    yield
                finally:
                    depths[key] -= 1
                return
            handle = open(lock_path, "a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0, os.SEEK_END)
                    if handle.tell() == 0:
                        handle.write(b"\0")
                        handle.flush()
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                    depths[key] = 1
                    try:
                        yield
                    finally:
                        depths.pop(key, None)
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                    depths[key] = 1
                    try:
                        yield
                    finally:
                        depths.pop(key, None)
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    def _next_checkpoint(self, *, status: str, event_id: str, journal_hash: str) -> tuple[dict[str, Any], dict[str, Any]]:
        previous = self.checkpoint()
        fields = {"profile": previous["profile"], "authority_id": previous["authority_id"], "epoch": previous["epoch"],
                  "sequence": previous["sequence"] + 1, "previous_checkpoint_hash": previous["checkpoint_hash"],
                  "event_id": event_id, "journal_hash": journal_hash, "status": status}
        for key in ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash"):
            if key in previous:
                fields[key] = previous[key]
        fields["checkpoint_hash"] = digest_object(JOURNAL_DOMAIN, fields)
        return previous, fields

    def _persist_checkpoint(self, previous: Mapping[str, Any], new: Mapping[str, Any]) -> None:
        self.witness.compare_and_set(previous, new)
        self._write_anchor(new)

    def _recover_quiescence_checkpoint(self, local: Mapping[str, Any], remote: Mapping[str, Any], rotation_id: str) -> bool:
        """Finish the only safe epoch-1 split commit: a durable quiescence row awaiting witness CAS."""
        if local.get("epoch") != 1 or local.get("status") != "rotation_quiesced":
            return False
        event_id = "authority-rotation-quiesce:" + rotation_id
        if local.get("event_id") != event_id:
            raise ContractError("ROTATION_QUIESCENCE_CONFLICT", "journal is frozen for a different rotation ID")
        if local.get("sequence", 0) < 1:
            raise ContractError("ROTATION_QUIESCENCE_CHECKPOINT_INVALID", "quiescence sequence has no predecessor")
        with self.lock, self._exclusive_process_lock():
            predecessor = self.db.execute("SELECT * FROM checkpoints WHERE sequence=?", (local["sequence"] - 1,)).fetchone()
            current_row = self.db.execute("SELECT * FROM checkpoints WHERE sequence=?", (local["sequence"],)).fetchone()
            if not predecessor or not current_row:
                raise ContractError("ROTATION_QUIESCENCE_CHECKPOINT_INVALID", "quiescence checkpoint chain is incomplete")
            prior = {"profile": local["profile"], "authority_id": local["authority_id"], "epoch": 1,
                     "sequence": predecessor["sequence"], "checkpoint_hash": predecessor["checkpoint_hash"],
                     "previous_checkpoint_hash": predecessor["previous_checkpoint_hash"], "event_id": predecessor["event_id"],
                     "journal_hash": predecessor["journal_hash"], "status": predecessor["status"]}
            if dict(remote) != prior or any(current_row[field] != local[field] for field in
                                             ("sequence", "checkpoint_hash", "previous_checkpoint_hash", "event_id", "journal_hash", "status")):
                raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "witness is not at the exact predecessor of the durable quiescence row")
            pending = self.db.execute("SELECT 1 FROM reservations WHERE status IN ('reserved','signing_started','signed','broadcast','reconciliation_required') LIMIT 1").fetchone()
            if pending:
                raise ContractError("ROTATION_PENDING_AUTHORIZATIONS", "cannot recover quiescence while an execution remains open")
            journal_hash = digest_object(JOURNAL_DOMAIN, {"operation": "authority_rotation_quiescence", "rotation_id": rotation_id,
                                                            "previous": prior["checkpoint_hash"]})
            fields = {"profile": local["profile"], "authority_id": local["authority_id"], "epoch": 1,
                      "sequence": prior["sequence"] + 1, "previous_checkpoint_hash": prior["checkpoint_hash"],
                      "event_id": event_id, "journal_hash": journal_hash, "status": "rotation_quiesced"}
            expected = {**fields, "checkpoint_hash": digest_object(JOURNAL_DOMAIN, fields)}
            if dict(local) != expected or current_row["previous_checkpoint_hash"] != prior["checkpoint_hash"]:
                raise ContractError("ROTATION_QUIESCENCE_CHECKPOINT_INVALID", "durable quiescence row does not match the canonical predecessor and rotation ID")
            self._persist_checkpoint(prior, expected)
            return True

    def quiesce_for_authority_rotation(self, rotation_id: str) -> dict[str, Any]:
        """Durably freeze epoch 1 at a witnessed checkpoint before certifying rotation."""
        if self.fresh_domain:
            raise ContractError("AUTHORITY_ROTATION_DOMAIN_FORBIDDEN", "fresh v0550 authority domain has no v0548 epoch-rotation path")
        if not rotation_id or len(rotation_id) > 128:
            raise ContractError("ROTATION_ID_INVALID", "rotation ID is required and must be at most 128 characters")
        with self.lock, self._exclusive_process_lock():
            local, remote = self.checkpoint(), self.witness.read()
            if local != remote:
                if not self._recover_quiescence_checkpoint(local, remote, rotation_id):
                    raise ContractError("INDEPENDENT_CHECKPOINT_DIVERGENCE", "journal and witness differ outside the recoverable quiescence commit")
            else:
                self._ensure_local_anchor()
            self.db.execute("BEGIN IMMEDIATE")
            try:
                current = self.checkpoint()
                event_id = "authority-rotation-quiesce:" + rotation_id
                if current["epoch"] == 1 and current["status"] == "rotation_quiesced":
                    if current["event_id"] != event_id:
                        raise ContractError("ROTATION_QUIESCENCE_CONFLICT", "journal is already frozen for a different rotation ID")
                    pending = self.db.execute("SELECT 1 FROM reservations WHERE status IN ('reserved','signing_started','signed','broadcast','reconciliation_required') LIMIT 1").fetchone()
                    if pending:
                        raise ContractError("ROTATION_PENDING_AUTHORIZATIONS", "open execution appeared after the journal was frozen")
                    self.db.execute("COMMIT")
                    witnessed = self.witness.read()
                    if witnessed != current:
                        try:
                            self._recover_quiescence_checkpoint(current, witnessed, rotation_id)
                        except Exception:
                            # The competing process may have completed the CAS after our read or
                            # the witness may have committed just before a transport timeout.
                            if self.witness.read() != current:
                                raise
                            self._ensure_local_anchor()
                    else:
                        self._ensure_local_anchor()
                    return current
                if current["epoch"] != 1:
                    raise ContractError("ROTATION_SOURCE_EPOCH_INVALID", "only authority epoch 1 may be quiesced")
                pending = self.db.execute("SELECT 1 FROM reservations WHERE status IN ('reserved','signing_started','signed','broadcast','reconciliation_required') LIMIT 1").fetchone()
                if pending:
                    raise ContractError("ROTATION_PENDING_AUTHORIZATIONS", "revoke unclaimed grants and resolve all open executions before quiescence")
                journal_hash = digest_object(JOURNAL_DOMAIN, {"operation": "authority_rotation_quiescence", "rotation_id": rotation_id, "previous": current["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="rotation_quiesced", event_id=event_id, journal_hash=journal_hash)
                self._write_state_checkpoint(new)
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self._persist_checkpoint(old, new)
            return new

    def reserve(self, bundle: Mapping[str, Any], registry: Mapping[str, Any], *, now, executor_id: str, fence: int, request_id: str) -> dict[str, Any]:
        from .registry import registry_release
        state = self._state(); current_epoch = state["epoch"]
        has_genesis = self._has_genesis_identity_table()
        release = registry_release(registry)
        if has_genesis:
            identity = self.db.execute("SELECT * FROM genesis_identity WHERE id=1").fetchone()
            from .bootstrap import FRESH_AUTHORITY_ID, verify_fresh_genesis_authorization
            if (self.authority_id != FRESH_AUTHORITY_ID or current_epoch != 1 or release != "v0550"
                    or identity is None or identity["registry_sha256"] != "sha256:" + hashlib.sha256(canonical_json(dict(registry))).hexdigest()):
                raise ContractError("REGISTRY_EPOCH_MISMATCH", "fresh genesis domain requires its exact v0550 registry at epoch 1")
            if self.registry is None:
                self.registry = registry
            verify_fresh_genesis_authorization(json.loads(identity["authorization_json"]), registry, allow_expired=True)
        elif ((self.authority_id == "thronos-earn-regtest-v0548" and current_epoch not in {1, 2})
              or (self.authority_id == "thronos-earn-regtest-v0548" and current_epoch == 1 and release != "v0547")
              or (self.authority_id == "thronos-earn-regtest-v0548" and current_epoch == 2 and release != "v0550")
              or self.authority_id not in {"thronos-earn-regtest-v0548"}):
            raise ContractError("REGISTRY_EPOCH_MISMATCH", "active registry release does not match the durable authority epoch")
        intent = verify_bundle(bundle, registry, now=now, expected_executor_id=executor_id, expected_fence=fence,
                               expected_authority_domain_id=self.authority_id if self.fresh_domain else None)
        request_hash = digest_object(b"thronos/v0548/reserve-request\n", {"bundle": dict(bundle), "request_id": request_id})
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized()
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                previous_req = self.db.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
                if previous_req:
                    if previous_req["request_hash"] != request_hash:
                        raise ContractError("REQUEST_REPLAY_CONFLICT", "request ID was reused with different content")
                    raise ContractError("AUTHORIZATION_REPLAYED", "authorization reservation request was already consumed")
                existing = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=? OR outpoint_key=?", (intent["authorization_ref"], f"{intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']}")).fetchone()
                if existing:
                    code = "OUTPOINT_ALREADY_RESERVED" if existing["outpoint_key"] != f"{intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']}" else "AUTHORIZATION_ALREADY_RESERVED"
                    raise ContractError(code, "authorization or input outpoint is already reserved")
                previous_cp = self.checkpoint()
                jhash = digest_object(JOURNAL_DOMAIN, {"operation": "reserve", "authorization_ref": intent["authorization_ref"], "binding_hash": bundle["grant"]["binding_hash"], "outpoint": intent["input_outpoint"], "previous": previous_cp["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="reserved", event_id=request_id, journal_hash=jhash)
                self.db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    intent["authorization_ref"], bundle["grant"]["binding_hash"], bundle["grant"]["grant_hash"],
                    f"{intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']}", "reserved",
                    json.dumps(intent, sort_keys=True), json.dumps(dict(bundle), sort_keys=True), None, None, None, None,
                    intent["tip_hash"], intent["tip_hash"], None))
                self._write_state_checkpoint(new)
                result = {"status": "reserved", "authorization_ref": intent["authorization_ref"], "checkpoint": new}
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?)", (request_id, "reserve", request_hash, json.dumps(result, sort_keys=True)))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return result

    def _write_state_checkpoint(self, checkpoint: Mapping[str, Any]) -> None:
        cursor = self.db.execute(
            "UPDATE state SET sequence=?,checkpoint_hash=?,previous_checkpoint_hash=?,journal_hash=?,event_id=?,status=? "
            "WHERE id=1 AND sequence=? AND checkpoint_hash=?",
            (checkpoint["sequence"], checkpoint["checkpoint_hash"], checkpoint["previous_checkpoint_hash"],
             checkpoint["journal_hash"], checkpoint["event_id"], checkpoint["status"],
             checkpoint["sequence"] - 1, checkpoint["previous_checkpoint_hash"]))
        if cursor.rowcount != 1:
            raise ContractError("CHECKPOINT_CAS_STALE", "checkpoint compare-and-swap lost its expected sequence/hash")
        self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", (checkpoint["sequence"], checkpoint["checkpoint_hash"], checkpoint["previous_checkpoint_hash"], checkpoint["event_id"], checkpoint["journal_hash"], checkpoint["status"]))

    def claim_signing(self, authorization_ref: str, *, request_id: str) -> dict[str, Any]:
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized(); self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                row = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (authorization_ref,)).fetchone()
                if not row: raise ContractError("RESERVATION_NOT_FOUND", "durable reservation does not exist")
                if row["status"] == "revoked": raise ContractError("AUTHORIZATION_REVOKED", "authorization was revoked")
                if row["status"] != "reserved": raise ContractError("SIGNING_CLAIM_ALREADY_CONSUMED", "one-time signing claim is already consumed")
                if self.db.execute("SELECT 1 FROM requests WHERE request_id=?", (request_id,)).fetchone():
                    raise ContractError("SIGNING_REQUEST_REPLAYED", "signing attempt request ID was already used")
                previous = self.checkpoint(); jhash = digest_object(JOURNAL_DOMAIN, {"operation": "signing_started", "authorization_ref": authorization_ref, "binding_hash": row["binding_hash"], "previous": previous["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="signing_started", event_id=request_id, journal_hash=jhash)
                self.db.execute("UPDATE reservations SET status='signing_started',updated_at=datetime('now') WHERE authorization_ref=? AND status='reserved'", (authorization_ref,))
                if self.db.execute("SELECT changes()").fetchone()[0] != 1: raise ContractError("SIGNING_CLAIM_LOST", "signing claim compare-and-set lost")
                self._write_state_checkpoint(new)
                result = {"status": "signing_started", "authorization_ref": authorization_ref, "attempt_id": request_id, "checkpoint": new}
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?)", (request_id, "signing_started", digest_object(JOURNAL_DOMAIN, result), json.dumps(result, sort_keys=True)))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return result

    def get_reservation(self, authorization_ref: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (authorization_ref,)).fetchone()
        if row is None: raise ContractError("RESERVATION_NOT_FOUND", "reservation does not exist")
        data = dict(row); data["intent"] = json.loads(data["intent_json"]); data["bundle"] = json.loads(data["bundle_json"])
        return data

    def persist_signing_stage(self, authorization_ref: str, signed_psbt: bytes) -> dict[str, Any]:
        """Durably save Core's partially signed PSBT before finalizepsbt.

        Recovery can finalize this exact stage without calling walletprocesspsbt
        or consuming another signing attempt.
        """
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized()
            row = self.get_reservation(authorization_ref)
            if row["status"] != "signing_started":
                raise ContractError("SIGNING_STAGE_STATE_INVALID", "signed PSBT stage requires the durable one-time claim")
            stage_hash = hashlib.sha256(signed_psbt).hexdigest()
            name = hashlib.sha256(authorization_ref.encode()).hexdigest() + ".psbt"
            target = self.artifact_dir / name
            if row.get("signing_stage_sha256"):
                if row["signing_stage_sha256"] != stage_hash:
                    raise ContractError("SIGNING_STAGE_CONFLICT", "a different signed PSBT stage is already durable")
                return {"status": "signing_stage_saved", "path": row["signing_stage_path"], "sha256": stage_hash, "replayed": True}
            self._atomic_private_write(target, signed_psbt)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                current = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (authorization_ref,)).fetchone()
                if not current or current["status"] != "signing_started": raise ContractError("SIGNING_STAGE_STATE_INVALID", "reservation changed before signed PSBT stage commit")
                previous = self.checkpoint()
                jhash = digest_object(JOURNAL_DOMAIN, {"operation": "signing_stage_saved", "authorization_ref": authorization_ref, "stage_sha256": stage_hash, "previous": previous["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="signing_stage_saved", event_id="signing-stage:" + authorization_ref, journal_hash=jhash)
                self.db.execute("UPDATE reservations SET signing_stage_path=?,signing_stage_sha256=?,updated_at=datetime('now') WHERE authorization_ref=? AND status='signing_started'", (str(target), stage_hash, authorization_ref))
                if self.db.execute("SELECT changes()").fetchone()[0] != 1: raise ContractError("SIGNING_STAGE_CAS_LOST", "signing stage compare-and-set lost")
                self._write_state_checkpoint(new); self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return {"status": "signing_stage_saved", "path": str(target), "sha256": stage_hash, "checkpoint": new, "replayed": False}

    def read_signing_stage(self, authorization_ref: str) -> bytes:
        row = self.get_reservation(authorization_ref)
        path, expected = row.get("signing_stage_path"), row.get("signing_stage_sha256")
        if not path or not expected:
            raise ContractError("SIGNING_OUTCOME_UNKNOWN", "no durable signed PSBT stage; do not retry signing")
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ContractError("SIGNING_STAGE_DIGEST_MISMATCH", "durable signed PSBT stage differs from journal")
        return data

    def revoke(self, authorization_ref: str, *, reason: str, request_id: str) -> dict[str, Any]:
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized(); self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                row = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (authorization_ref,)).fetchone()
                if row is None: raise ContractError("RESERVATION_NOT_FOUND", "reservation does not exist")
                if row["status"] != "reserved": raise ContractError("REVOKE_AFTER_SIGNING_FORBIDDEN", "post-claim revocation requires reconciliation")
                prev = self.checkpoint(); jhash = digest_object(JOURNAL_DOMAIN, {"operation": "revoked", "authorization_ref": authorization_ref, "reason": reason, "previous": prev["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="revoked", event_id=request_id, journal_hash=jhash)
                self.db.execute("UPDATE reservations SET status='revoked',revoked_reason=?,updated_at=datetime('now') WHERE authorization_ref=? AND status='reserved'", (reason, authorization_ref))
                if self.db.execute("SELECT changes()").fetchone()[0] != 1: raise ContractError("REVOCATION_CAS_LOST", "authorization changed before revocation")
                self._write_state_checkpoint(new); self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return {"status": "revoked", "authorization_ref": authorization_ref, "checkpoint": new}

    def apply_authority_rotation(self, certificate: Mapping[str, Any], old_registry: Mapping[str, Any],
                                 new_registry: Mapping[str, Any]) -> dict[str, Any]:
        """Migrate the signer journal only after the independent witness commits."""
        from .rotation import OPEN_EXECUTION_STATES, rotation_checkpoint, verify_rotation_certificate
        verify_rotation_certificate(certificate, old_registry, new_registry)
        expected_old = dict(certificate["from_checkpoint"])
        target = rotation_checkpoint(expected_old, certificate)
        if self.authority_id != expected_old["authority_id"]:
            raise ContractError("ROTATION_AUTHORITY_SCOPE_MISMATCH", "journal belongs to a different authority domain")
        with self.lock, self._exclusive_process_lock():
            local = self.checkpoint()
            if local not in (expected_old, target):
                raise ContractError("ROTATION_CHECKPOINT_STALE", "local journal is neither the signed source nor migrated checkpoint")
            try:
                anchor = json.loads(self.anchor_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ContractError("LOCAL_ANCHOR_MISSING_OR_INVALID", "rotation requires a readable existing rollback anchor") from exc
            old_anchor = {k: expected_old[k] for k in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
            target_anchor = {k: target[k] for k in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
            if anchor not in (old_anchor, target_anchor):
                raise ContractError("LOCAL_ROLLBACK_OR_CRASH_DIVERGENCE", "local anchor is not at the source or target rotation checkpoint")
            if local == expected_old and anchor != old_anchor:
                raise ContractError("LOCAL_ROLLBACK_OR_CRASH_DIVERGENCE", "an epoch-1 database paired with an epoch-2 anchor indicates rollback")
            if self.witness.read() != target:
                raise ContractError("ROTATION_WITNESS_NOT_COMMITTED", "rotate the independent Windows witness before migrating the Debian journal")
            self.db.execute("CREATE TABLE IF NOT EXISTS authority_rotations (rotation_id TEXT PRIMARY KEY, certificate_hash TEXT NOT NULL UNIQUE, from_epoch INTEGER NOT NULL UNIQUE, to_epoch INTEGER NOT NULL UNIQUE, previous_checkpoint_hash TEXT NOT NULL, checkpoint_hash TEXT NOT NULL UNIQUE, certificate_json TEXT NOT NULL)")
            prior = self.db.execute("SELECT * FROM authority_rotations WHERE rotation_id=? OR certificate_hash=? OR from_epoch=? OR to_epoch=?",
                                    (certificate["rotation_id"], certificate["certificate_hash"], certificate["from_epoch"], certificate["to_epoch"])).fetchone()
            if local == target:
                if not prior or prior["rotation_id"] != certificate["rotation_id"] or prior["certificate_hash"] != certificate["certificate_hash"] or prior["checkpoint_hash"] != target["checkpoint_hash"]:
                    raise ContractError("ROTATION_REPLAY_CONFLICT", "target checkpoint lacks its exact durable rotation record")
                self._write_anchor(target)
                self.epoch = target["epoch"]
                return {"status": "already_migrated", "checkpoint": target, "rotation_id": certificate["rotation_id"]}
            if prior:
                raise ContractError("ROTATION_REPLAY_CONFLICT", "rotation epoch or identifier was already consumed by different evidence")
            pending = self.db.execute("SELECT authorization_ref,status FROM reservations WHERE status IN (" + ",".join("?" for _ in OPEN_EXECUTION_STATES) + ") ORDER BY authorization_ref", OPEN_EXECUTION_STATES).fetchall()
            if pending:
                raise ContractError("ROTATION_PENDING_AUTHORIZATIONS", "revoke unclaimed grants and resolve all other open executions before migration")
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if self.checkpoint() != expected_old:
                    raise ContractError("ROTATION_CHECKPOINT_STALE", "journal changed while migration was being prepared")
                cursor = self.db.execute(
                    "UPDATE state SET epoch=?,sequence=?,checkpoint_hash=?,previous_checkpoint_hash=?,journal_hash=?,event_id=?,status=? "
                    "WHERE id=1 AND authority_id=? AND epoch=? AND sequence=? AND checkpoint_hash=?",
                    (target["epoch"], target["sequence"], target["checkpoint_hash"], target["previous_checkpoint_hash"],
                     target["journal_hash"], target["event_id"], target["status"], target["authority_id"],
                     expected_old["epoch"], expected_old["sequence"], expected_old["checkpoint_hash"]))
                if cursor.rowcount != 1:
                    raise ContractError("ROTATION_JOURNAL_CAS_LOST", "journal compare-and-swap did not update exactly one source checkpoint")
                self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", (target["sequence"], target["checkpoint_hash"], target["previous_checkpoint_hash"], target["event_id"], target["journal_hash"], target["status"]))
                self.db.execute("INSERT INTO authority_rotations VALUES(?,?,?,?,?,?,?)", (
                    certificate["rotation_id"], certificate["certificate_hash"], certificate["from_epoch"], certificate["to_epoch"],
                    expected_old["checkpoint_hash"], target["checkpoint_hash"], json.dumps(dict(certificate), sort_keys=True, separators=(",", ":"))))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self._write_anchor(target)
            self.epoch = target["epoch"]
            return {"status": "migrated", "checkpoint": target, "rotation_id": certificate["rotation_id"]}

    def persist_signed_transaction(self, authorization_ref: str, raw_tx: bytes, receipt: Mapping[str, Any], registry: Mapping[str, Any]) -> dict[str, Any]:
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized()
            row = self.get_reservation(authorization_ref)
            if row["status"] != "signing_started": raise ContractError("SIGNING_STATE_INVALID", "only a claimed signing attempt can attach a receipt")
            verify_signed_receipt(receipt, registry, row["bundle"])
            if hashlib.sha256(raw_tx).hexdigest() != receipt["raw_tx_sha256"]: raise ContractError("SIGNED_BYTES_HASH_MISMATCH", "raw signed bytes differ from receipt")
            name = hashlib.sha256(authorization_ref.encode()).hexdigest() + ".tx"
            target = self.artifact_dir / name
            self._atomic_private_write(target, raw_tx)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                current = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (authorization_ref,)).fetchone()
                if not current or current["status"] != "signing_started": raise ContractError("SIGNING_STATE_INVALID", "reservation changed before receipt commit")
                prev = self.checkpoint(); jhash = digest_object(JOURNAL_DOMAIN, {"operation": "signed", "authorization_ref": authorization_ref, "receipt_hash": receipt["receipt_hash"], "raw_tx_sha256": receipt["raw_tx_sha256"], "previous": prev["checkpoint_hash"]})
                old, new = self._next_checkpoint(status="signed", event_id=receipt["receipt_id"], journal_hash=jhash)
                self.db.execute("UPDATE reservations SET status='signed',raw_tx_path=?,receipt_json=?,updated_at=datetime('now') WHERE authorization_ref=? AND status='signing_started'", (str(target), json.dumps(dict(receipt), sort_keys=True), authorization_ref))
                self._write_state_checkpoint(new)
                self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (receipt["receipt_id"], authorization_ref, "signed", 1, receipt["receipt_hash"], json.dumps(dict(receipt), sort_keys=True)))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return {"status": "signed", "receipt": dict(receipt), "artifact": str(target), "checkpoint": new}

    @staticmethod
    def _atomic_private_write(target: Path, data: bytes) -> None:
        fd, temp = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
        try:
            if os.name != "nt": os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle: handle.write(data); handle.flush(); os.fsync(handle.fileno())
            os.replace(temp, target)
            if os.name != "nt":
                dfd = os.open(target.parent, os.O_RDONLY)
                try: os.fsync(dfd)
                finally: os.close(dfd)
        finally:
            if os.path.exists(temp): os.unlink(temp)

    def read_signed_transaction(self, authorization_ref: str) -> bytes:
        row = self.get_reservation(authorization_ref)
        if row["status"] not in {"signed", "broadcast", "confirmed"} or not row["raw_tx_path"]:
            raise ContractError("SIGNED_TRANSACTION_NOT_AVAILABLE", "durable signed transaction is not available")
        return Path(row["raw_tx_path"]).read_bytes()

    def append_event(self, event: Mapping[str, Any], registry: Mapping[str, Any]) -> dict[str, Any]:
        verify_settlement_event(event, registry)
        ref = event["authorization_ref"]
        with self.lock, self._exclusive_process_lock():
            self.assert_synchronized(); self.db.execute("BEGIN IMMEDIATE")
            try:
                self._assert_not_rotation_quiesced()
                old_row = self.db.execute("SELECT * FROM events WHERE event_id=?", (event["event_id"],)).fetchone()
                if old_row:
                    if old_row["event_hash"] != event["event_hash"]: raise ContractError("EVENT_REPLAY_CONFLICT", "event ID has conflicting signed evidence")
                    self.db.execute("COMMIT"); return {**json.loads(old_row["event_json"]), "replayed": True}
                reservation = self.db.execute("SELECT * FROM reservations WHERE authorization_ref=?", (ref,)).fetchone()
                if not reservation or not reservation["receipt_json"]: raise ContractError("RECEIPT_REQUIRED", "signed execution receipt must be durable first")
                receipt = json.loads(reservation["receipt_json"])
                if event["receipt_hash"] != receipt["receipt_hash"] or event["grant_hash"] != reservation["grant_hash"]:
                    raise ContractError("EVENT_BINDING_MISMATCH", "event does not reference durable receipt and grant")
                version = self.db.execute("SELECT COALESCE(MAX(event_version),1) FROM events WHERE authorization_ref=?", (ref,)).fetchone()[0] + 1
                if event["event_version"] != version: raise ContractError("EVENT_VERSION_REPLAYED", "settlement event version must be next and monotonic")
                allowed = {"signed": {"broadcast", "reconciliation_required"}, "broadcast": {"confirmed", "reconciliation_required"},
                           "reconciliation_required": {"broadcast", "confirmed"}, "confirmed": {"reconciliation_required"}}
                if event["event_state"] not in allowed.get(reservation["status"], set()):
                    raise ContractError("EVENT_STATE_TRANSITION_INVALID", "settlement event is not allowed from current state")
                if event["event_state"] == "confirmed" and event["confirmations"] < 6: raise ContractError("SIX_CONFIRMATION_GATE", "six confirmations are required")
                prev = self.checkpoint(); jhash = digest_object(JOURNAL_DOMAIN, {"operation": event["event_state"], "event_hash": event["event_hash"], "previous": prev["checkpoint_hash"]})
                old, new = self._next_checkpoint(status=event["event_state"], event_id=event["event_id"], journal_hash=jhash)
                self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (event["event_id"], ref, event["event_state"], event["event_version"], event["event_hash"], json.dumps(dict(event), sort_keys=True)))
                self.db.execute("UPDATE reservations SET status=?,updated_at=datetime('now') WHERE authorization_ref=?", (event["event_state"], ref))
                self._write_state_checkpoint(new); self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK"); raise
            self._persist_checkpoint(old, new)
            return {**dict(event), "checkpoint": new, "replayed": False}
