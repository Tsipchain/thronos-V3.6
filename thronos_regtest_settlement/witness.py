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
                unknown = tables - {"witness_state", "authority_rotations", "genesis_authorizations", "sqlite_sequence"}
                if unknown:
                    raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "witness contains unrecognized durable tables")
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


def serve_witness(database: str, host: str, port: int, cert: str, key: str, client_ca: str, expected_client_cn: str = "thronos-regtest-signer") -> None:
    store = SQLiteWitness(database)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Only operation codes; do not log payloads or client certificate data.
            print("witness", self.command, self.path, self.address_string())
        def _write(self, status: int, payload: Mapping[str, Any]) -> None:
            data = canonical_json(dict(payload)); self.send_response(status)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def _authorized_client(self) -> bool:
            cert_info = self.connection.getpeercert()
            common_names = [value for group in cert_info.get("subject", ()) for name, value in group if name == "commonName"]
            return expected_client_cn in common_names
        def do_GET(self) -> None:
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
            if not self._authorized_client(): self._write(403, {"ok": False, "code": "CLIENT_IDENTITY_INVALID"}); return
            if self.path != "/v1/checkpoint": self._write(404, {"ok": False}); return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > 65536: raise ContractError("REQUEST_SIZE_INVALID", "checkpoint body size invalid")
                payload = strict_json(self.rfile.read(size))
                checkpoint = store.compare_and_set(payload["expected"], payload["checkpoint"])
                self._write(200, {"ok": True, "checkpoint": checkpoint})
            except ContractError as exc:
                self._write(409, {"ok": False, "code": exc.code})
            except Exception:
                self._write(400, {"ok": False, "code": "INVALID_REQUEST"})
    server = ThreadingHTTPServer((host, port), Handler)
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(certfile=cert, keyfile=key); tls.load_verify_locations(cafile=client_ca); tls.verify_mode = ssl.CERT_REQUIRED
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
