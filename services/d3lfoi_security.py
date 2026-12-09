"""D3lfoi role authentication, replay control, and append-only audit events.

Credential secrets are accepted only by the login request body or local
``getpass`` tooling. They are never accepted from query strings and are never
included in audit records. This module does not grant settlement authority.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flask import g, jsonify, request

AUTH_SCHEMA = "thronos/d3lfoi-auth/v1"
MAX_REQUEST_AGE_SECONDS = 60
SESSION_TTL_SECONDS = 15 * 60
PBKDF2_ROUNDS = 600_000
_NONCE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
_ROLES: dict[str, frozenset[str]] = {
    "viewer": frozenset({"d3lfoi:read"}),
    "operator": frozenset({"d3lfoi:read", "d3lfoi:chat"}),
    "governance_admin": frozenset({"d3lfoi:read", "d3lfoi:chat", "d3lfoi:governance"}),
    "security_admin": frozenset({"d3lfoi:read", "d3lfoi:chat", "d3lfoi:governance", "d3lfoi:credentials"}),
}
_ADMIN_SECRET_QUERY_NAMES = {"secret", "adminsecret", "admin_secret", "x-admin-secret"}
_SENSITIVE_QUERY_NAMES = _ADMIN_SECRET_QUERY_NAMES | {
    "password", "passwd", "token", "authorization", "api_key", "apikey", "credential",
}


class D3lfoiAuthError(ValueError):
    def __init__(self, code: str, status: int = 401):
        super().__init__(code)
        self.code, self.status = code, status


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


@dataclass(frozen=True)
class D3lfoiPrincipal:
    username: str
    role: str
    session_id: str


class D3lfoiSecurityStore:
    """Use SQLite transactions for credential, session, nonce, and audit state."""

    def __init__(self, db_path: str | os.PathLike[str], *, clock=time.time):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        self._secure_file_permissions()
        return con

    def _secure_file_permissions(self) -> None:
        # SQLite creates WAL/SHM sidecars after the main database. Keep all
        # credential/session material private on POSIX, not just the DB file.
        for path in (self.db_path, Path(str(self.db_path) + "-wal"), Path(str(self.db_path) + "-shm")):
            try:
                if path.exists():
                    os.chmod(path, 0o600)
            except OSError:
                # Windows ACLs are managed by the installer/host policy.
                if os.name != "nt":
                    raise

    @contextmanager
    def _connection(self):
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    def _initialize(self) -> None:
        with self._connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS d3lfoi_credentials(
                    username TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL,
                    verifier BLOB NOT NULL, revision INTEGER NOT NULL,
                    status TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS d3lfoi_sessions(
                    session_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                    csrf_hash TEXT NOT NULL, username TEXT NOT NULL, credential_revision INTEGER NOT NULL,
                    created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS d3lfoi_nonces(
                    nonce_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS d3lfoi_audit(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, event_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS d3lfoi_security_state(
                    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, registry_hash TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS d3lfoi_audit_no_update
                BEFORE UPDATE ON d3lfoi_audit BEGIN SELECT RAISE(ABORT,'d3lfoi audit is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS d3lfoi_audit_no_delete
                BEFORE DELETE ON d3lfoi_audit BEGIN SELECT RAISE(ABORT,'d3lfoi audit is append-only'); END;
            """)
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        self.verify_audit_chain()
        self.verify_registry_state()

    def verify_registry_state(self) -> None:
        with self._connection() as con:
            state = con.execute("SELECT revision,registry_hash FROM d3lfoi_security_state WHERE id=1").fetchone()
            rows = [dict(r) for r in con.execute("SELECT username,role,revision,status FROM d3lfoi_credentials ORDER BY username")]
            if not rows and state is None:
                return
            if state is None or not hmac.compare_digest(state["registry_hash"], _digest(_canonical(rows))):
                raise D3lfoiAuthError("credential_registry_rollback_or_tamper", 503)

    @staticmethod
    def _verifier(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS, dklen=32)

    def _append_audit(self, con: sqlite3.Connection, *, actor: str, action: str,
                      route: str, result: str, role: str = "") -> None:
        prior = con.execute("SELECT event_hash FROM d3lfoi_audit ORDER BY seq DESC LIMIT 1").fetchone()
        previous = prior[0] if prior else "0" * 64
        event = {"schema": AUTH_SCHEMA, "at": int(self.clock()), "actor_hash": _digest(actor.encode()),
                 "role": role, "action": action, "route": route.split("?", 1)[0][:256], "result": result}
        event_json = _canonical(event).decode("ascii")
        event_hash = _digest(bytes.fromhex(previous) + event_json.encode("ascii"))
        con.execute("INSERT INTO d3lfoi_audit(event_json,previous_hash,event_hash) VALUES(?,?,?)",
                    (event_json, previous, event_hash))

    def verify_audit_chain(self) -> None:
        with self._connection() as con:
            previous = "0" * 64
            for row in con.execute("SELECT event_json,previous_hash,event_hash FROM d3lfoi_audit ORDER BY seq"):
                if row["previous_hash"] != previous:
                    raise D3lfoiAuthError("audit_chain_broken", 503)
                event_hash = _digest(bytes.fromhex(previous) + row["event_json"].encode("ascii"))
                if not hmac.compare_digest(event_hash, row["event_hash"]):
                    raise D3lfoiAuthError("audit_chain_broken", 503)
                previous = event_hash

    def credential_exists(self, username: str) -> bool:
        with self._connection() as con:
            return con.execute("SELECT 1 FROM d3lfoi_credentials WHERE username=? AND status='active'", (username,)).fetchone() is not None

    def provision(self, username: str, password: str, role: str, *, replace_existing: bool = False) -> int:
        username = username.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,64}", username) or role not in _ROLES:
            raise D3lfoiAuthError("credential_record_invalid", 400)
        if not isinstance(password, str) or len(password) < 16 or len(password) > 1024:
            raise D3lfoiAuthError("credential_policy_rejected", 400)
        now = int(self.clock())
        salt = secrets.token_bytes(16)
        verifier = self._verifier(password, salt)
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute("SELECT revision,role FROM d3lfoi_credentials WHERE username=?", (username,)).fetchone()
                if row and not replace_existing:
                    raise D3lfoiAuthError("credential_already_exists", 409)
                if row:
                    if role != row["role"]:
                        raise D3lfoiAuthError("role_change_requires_separate_approval", 403)
                    revision = int(row["revision"]) + 1
                    con.execute("UPDATE d3lfoi_credentials SET salt=?,verifier=?,revision=?,status='active',updated_at=? WHERE username=?",
                                (salt, verifier, revision, now, username))
                    con.execute("UPDATE d3lfoi_sessions SET revoked=1 WHERE username=?", (username,))
                    action = "credential_rotated"
                else:
                    revision = 1
                    con.execute("INSERT INTO d3lfoi_credentials VALUES(?,?,?,?,?,'active',?,?)",
                                (username, role, salt, verifier, revision, now, now))
                    action = "credential_added"
                state = con.execute("SELECT revision FROM d3lfoi_security_state WHERE id=1").fetchone()
                registry_revision = int(state[0]) + 1 if state else 1
                rows = [dict(r) for r in con.execute("SELECT username,role,revision,status FROM d3lfoi_credentials ORDER BY username")]
                registry_hash = _digest(_canonical(rows))
                if state:
                    con.execute("UPDATE d3lfoi_security_state SET revision=?,registry_hash=? WHERE id=1", (registry_revision, registry_hash))
                else:
                    con.execute("INSERT INTO d3lfoi_security_state VALUES(1,?,?)", (registry_revision, registry_hash))
                self._append_audit(con, actor=username, action=action, route="local credential tool", result="success", role=role)
                con.execute("COMMIT")
                return revision
            except Exception:
                con.execute("ROLLBACK")
                raise

    def revoke(self, username: str, *, actor: str) -> None:
        now = int(self.clock())
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                cur = con.execute("UPDATE d3lfoi_credentials SET status='revoked',revision=revision+1,updated_at=? WHERE username=? AND status='active'", (now, username))
                if cur.rowcount != 1:
                    raise D3lfoiAuthError("credential_not_active", 404)
                con.execute("UPDATE d3lfoi_sessions SET revoked=1 WHERE username=?", (username,))
                rows = [dict(r) for r in con.execute("SELECT username,role,revision,status FROM d3lfoi_credentials ORDER BY username")]
                state = con.execute("SELECT revision FROM d3lfoi_security_state WHERE id=1").fetchone()
                revision = int(state[0]) + 1 if state else 1
                reg_hash = _digest(_canonical(rows))
                con.execute("INSERT INTO d3lfoi_security_state(id,revision,registry_hash) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,registry_hash=excluded.registry_hash", (revision, reg_hash))
                self._append_audit(con, actor=actor, action="credential_revoked", route="local credential tool", result="success")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def _consume_nonce(self, con: sqlite3.Connection, nonce: str, timestamp: str, *, now: int) -> None:
        if not _NONCE.fullmatch(nonce):
            raise D3lfoiAuthError("request_nonce_required", 401)
        try:
            stamp = int(timestamp)
        except (TypeError, ValueError):
            raise D3lfoiAuthError("request_timestamp_required", 401)
        if abs(now - stamp) > MAX_REQUEST_AGE_SECONDS:
            raise D3lfoiAuthError("request_expired", 401)
        try:
            con.execute("INSERT INTO d3lfoi_nonces(nonce_hash,expires_at) VALUES(?,?)", (_digest(nonce.encode()), now + MAX_REQUEST_AGE_SECONDS * 2))
        except sqlite3.IntegrityError as exc:
            raise D3lfoiAuthError("request_replayed", 401) from exc
        con.execute("DELETE FROM d3lfoi_nonces WHERE expires_at < ?", (now,))

    def login(self, username: str, password: str, *, timestamp: str, nonce: str, route: str) -> tuple[str, str, int]:
        now = int(self.clock())
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                self._consume_nonce(con, nonce, timestamp, now=now)
                row = con.execute("SELECT * FROM d3lfoi_credentials WHERE username=?", (username,)).fetchone()
                valid = bool(row and row["status"] == "active" and hmac.compare_digest(self._verifier(password, bytes(row["salt"])), bytes(row["verifier"])))
                if not valid:
                    self._append_audit(con, actor=username or "unknown", action="login", route=route, result="denied")
                    con.execute("COMMIT")
                    raise D3lfoiAuthError("invalid_credentials", 401)
                token, csrf, session_id = secrets.token_urlsafe(32), secrets.token_urlsafe(24), secrets.token_urlsafe(18)
                expires = now + SESSION_TTL_SECONDS
                con.execute("INSERT INTO d3lfoi_sessions VALUES(?,?,?,?,?,?,?,0)",
                            (session_id, _digest(token.encode()), _digest(csrf.encode()), username, row["revision"], now, expires))
                self._append_audit(con, actor=username, action="login", route=route, result="success", role=row["role"])
                con.execute("COMMIT")
                return token, csrf, expires
            except D3lfoiAuthError as exc:
                if con.in_transaction:
                    if exc.code in {"request_nonce_required", "request_timestamp_required", "request_expired", "request_replayed"}:
                        self._append_audit(con, actor=username or "unknown", action="login", route=route, result=exc.code)
                        con.execute("COMMIT")
                    else:
                        con.execute("ROLLBACK")
                raise
            except Exception:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    def authorize(self, scope: str, *, token: str, csrf: str, timestamp: str, nonce: str,
                  method: str, route: str) -> D3lfoiPrincipal:
        now = int(self.clock())
        if not token:
            self.audit_denial(route, "anonymous", "session_missing")
            raise D3lfoiAuthError("authentication_required", 401)
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute("""SELECT s.*,c.role,c.status,c.revision AS current_revision FROM d3lfoi_sessions s
                    JOIN d3lfoi_credentials c ON c.username=s.username
                    WHERE s.token_hash=?""", (_digest(token.encode()),)).fetchone()
                if not row or row["revoked"] or row["status"] != "active" or row["expires_at"] <= now or row["credential_revision"] != row["current_revision"]:
                    self._append_audit(con, actor=row["username"] if row else "unknown", action="request", route=route, result="expired_or_revoked", role=row["role"] if row else "")
                    con.execute("COMMIT")
                    raise D3lfoiAuthError("session_expired_or_revoked", 401)
                if scope not in _ROLES.get(row["role"], frozenset()):
                    self._append_audit(con, actor=row["username"], action="request", route=route, result="forbidden", role=row["role"])
                    con.execute("COMMIT")
                    raise D3lfoiAuthError("role_forbidden", 403)
                # Every authenticated request is fresh and single-use, including reads.
                # This prevents captured browser/API requests from being replayed to
                # inspect or mutate governance state inside the validity window.
                self._consume_nonce(con, nonce, timestamp, now=now)
                if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                    if not hmac.compare_digest(_digest(csrf.encode()), row["csrf_hash"]):
                        self._append_audit(con, actor=row["username"], action="request", route=route, result="csrf_denied", role=row["role"])
                        con.execute("COMMIT")
                        raise D3lfoiAuthError("csrf_rejected", 403)
                action = "read" if method.upper() in {"GET", "HEAD", "OPTIONS"} else "write"
                self._append_audit(con, actor=row["username"], action=action, route=route, result="authorized", role=row["role"])
                con.execute("COMMIT")
                return D3lfoiPrincipal(row["username"], row["role"], row["session_id"])
            except D3lfoiAuthError as exc:
                if con.in_transaction:
                    if exc.code in {"request_nonce_required", "request_timestamp_required", "request_expired", "request_replayed"}:
                        actor = row["username"] if row else "unknown"
                        role = row["role"] if row else ""
                        self._append_audit(con, actor=actor, action="request", route=route, result=exc.code, role=role)
                        con.execute("COMMIT")
                    else:
                        con.execute("ROLLBACK")
                raise
            except Exception:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    def audit_denial(self, route: str, actor: str, result: str) -> None:
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                self._append_audit(con, actor=actor, action="request", route=route, result=result)
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def logout(self, token: str, *, route: str) -> None:
        with self._connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                row = con.execute("SELECT username FROM d3lfoi_sessions WHERE token_hash=?", (_digest(token.encode()),)).fetchone()
                con.execute("UPDATE d3lfoi_sessions SET revoked=1 WHERE token_hash=?", (_digest(token.encode()),))
                self._append_audit(con, actor=row["username"] if row else "unknown", action="logout", route=route, result="success")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def audit_events(self) -> list[dict[str, Any]]:
        self.verify_audit_chain()
        with self._connection() as con:
            return [json.loads(row[0]) for row in con.execute("SELECT event_json FROM d3lfoi_audit ORDER BY seq")]


_STORE: D3lfoiSecurityStore | None = None
_STORE_PATH: str | None = None


def get_security_store() -> D3lfoiSecurityStore:
    global _STORE, _STORE_PATH
    path = os.getenv("THRONOS_D3LFOI_AUTH_DB", "data/d3lfoi_security.sqlite3")
    if _STORE is None or _STORE_PATH != path:
        _STORE = D3lfoiSecurityStore(path)
        _STORE_PATH = path
    return _STORE


def request_nonce_headers() -> tuple[str, str]:
    return request.headers.get("X-D3lfoi-Timestamp", ""), request.headers.get("X-D3lfoi-Nonce", "")


def reject_admin_secret_query_parameter():
    """Reject ADMIN_SECRET-shaped query arguments across the monolith."""
    if any(key.strip().lower() in _ADMIN_SECRET_QUERY_NAMES for key in request.args.keys()):
        return jsonify(ok=False, error="credential_query_parameter_rejected"), 400
    return None


def reject_sensitive_credential_query_parameters():
    """Reject credential-shaped query arguments on D3lfoi endpoints."""
    if any(key.strip().lower() in _SENSITIVE_QUERY_NAMES for key in request.args.keys()):
        return jsonify(ok=False, error="credential_query_parameter_rejected"), 400
    return None


def authorize_flask_request(scope: str):
    """Return Flask denial response or bind a verified principal to ``g``."""
    rejected = reject_sensitive_credential_query_parameters()
    if rejected:
        return rejected
    token = (request.cookies.get("d3lfoi_session") or "").strip()
    authorization = (request.headers.get("Authorization") or "").strip()
    if authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    csrf = (request.headers.get("X-D3lfoi-CSRF") or "").strip()
    timestamp, nonce = request_nonce_headers()
    try:
        principal = get_security_store().authorize(scope, token=token, csrf=csrf,
            timestamp=timestamp, nonce=nonce, method=request.method, route=request.path)
        g.d3lfoi_principal = principal
        return None
    except D3lfoiAuthError as exc:
        return jsonify(ok=False, error=exc.code), exc.status


def login_flask_request():
    rejected = reject_sensitive_credential_query_parameters()
    if rejected:
        return rejected
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) - {"username", "password"}:
        return jsonify(ok=False, error="login_payload_invalid"), 400
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify(ok=False, error="login_payload_invalid"), 400
    timestamp, nonce = request_nonce_headers()
    try:
        token, csrf, expires = get_security_store().login(username, password,
            timestamp=timestamp, nonce=nonce, route=request.path)
    except D3lfoiAuthError as exc:
        return jsonify(ok=False, error=exc.code), exc.status
    response = jsonify(ok=True, csrf_token=csrf, expires_at=expires)
    response.set_cookie("d3lfoi_session", token, max_age=SESSION_TTL_SECONDS,
                        httponly=True, secure=request.is_secure, samesite="Strict", path="/")
    response.headers["Cache-Control"] = "no-store"
    return response
