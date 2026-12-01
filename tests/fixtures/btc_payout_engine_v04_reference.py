"""Loopback-only v0.4 reference server used by contract tests.

This is deliberately a test fixture, not a production payout service. It has
no Bitcoin RPC access, no signing key and no public listener.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .btc_payout_engine_v04_crypto import (
    GrantExecutionGuard,
    SERVER_KEY_ID,
    canonical_json_v1,
    fixture_keyring,
    make_execution_grant,
    make_reconciliation_receipt,
    verify_execution_grant,
)


VERSION = "btc-payout-engine/v0.4"
BASE_PATH = "/api/internal/v1/btc-payout-engine/v0.4"
ENGINE_ID = "payout-engine-regtest-01"
KEY_ID = "engine-regtest-key-01"
SECRET = b"v04-regtest-test-secret"
TERMS_HASH = "sha256:399439aaf64604bca857823533788a7d9870f617e5a276701bf675038ee699b6"
SNAPSHOT_HASH = "sha256:a6ada36d0380e46a8ded3fc955020105d6a8806b6ed19e4e22cf6d4d84b7af0b"
EVIDENCE_HASH = "sha256:e9cddfd87604e84db259d170a858b02d59e916915ee86d5055c90ee6e3873dbd"
TXID = "2222222222222222222222222222222222222222222222222222222222222222"


def canonical_json(value: Any) -> bytes:
    return canonical_json_v1(value)


def domain_hash(domain: str, value: Any) -> str:
    return "sha256:" + hashlib.sha256(f"thronos/{domain}/v1\n".encode() + canonical_json(value)).hexdigest()


def canonical_query(params: dict[str, str] | None) -> str:
    if not params:
        return ""
    pairs = []
    for key, value in params.items():
        pairs.append((urllib.parse.quote(str(key), safe="-._~"), urllib.parse.quote(str(value), safe="-._~")))
    return "&".join(f"{key}={value}" for key, value in sorted(pairs))


def canonical_request(timestamp: str, nonce: str, method: str, path: str, query: str, body: bytes) -> bytes:
    body_hash = hashlib.sha256(body).hexdigest()
    return "\n".join([timestamp, nonce, method.upper(), path, query, body_hash]).encode("utf-8")


def sign_request(secret: bytes, timestamp: str, nonce: str, method: str, path: str, query: str, body: bytes) -> str:
    digest = hmac.new(secret, canonical_request(timestamp, nonce, method, path, query, body), hashlib.sha256).digest()
    return "v1=" + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sample_job() -> dict[str, Any]:
    return {
        "contract_version": VERSION,
        "cashout_id": "cashout_regtest_0001",
        "authorization_ref": "auth_regtest_0001",
        "destination_address": "mfWyW5fc9NUj75YAnFgoRLrjxgLDn2MMth",
        "amount_sat": 125000,
        "network": "regtest",
        "expires_at": "2026-12-01T16:00:00Z",
        "required_confirmations": 6,
        "terms_hash": TERMS_HASH,
        "reserve_attestation": {
            "attestation_id": "reserve-regtest-0001",
            "snapshot_hash": SNAPSHOT_HASH,
            "network": "regtest",
            "confirmed_height": 120,
            "canonical_block_hash": "11" * 32,
            "available_confirmed_sat": 5000000,
            "required_sat": 125000,
            "valid_until": "2026-12-01T15:55:00Z",
            "verifier_version": "regtest-reserve-v1",
        },
    }


class ReferenceHttpError(RuntimeError):
    def __init__(self, status: int, body: dict[str, Any]):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


class ReferenceState:
    """Durable-state-shaped in-memory backend for the isolated tests."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.job = sample_job()
        self.state = "approved"
        self.fence_token = 0
        self.lease_id: str | None = None
        self.current_executor_id: str | None = None
        self.lease_expires = 0.0
        self.claims: dict[str, dict[str, Any]] = {}
        self.renewals: dict[str, dict[str, Any]] = {}
        self.events: dict[str, tuple[str, dict[str, Any]]] = {}
        self.observations: dict[str, dict[str, Any]] = {}
        self.receipts: dict[str, dict[str, Any]] = {}
        self.used_nonces: set[str] = set()
        self.audit_number = 0
        self.grant_guard = GrantExecutionGuard.empty()

    def expire_lease(self) -> None:
        with self.lock:
            self.lease_expires = 0.0

    def _audit_hash(self, event: dict[str, Any]) -> str:
        self.audit_number += 1
        return domain_hash("audit", {"number": self.audit_number, "event": event})

    def claim(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            key = body["idempotency_key"]
            if key in self.claims:
                return self.claims[key]
            if self.lease_id and self.lease_expires > time.time():
                raise ReferenceHttpError(409, {"error": {"code": "lease_unavailable", "message": "Job is leased.", "retryable": True}})
            self.fence_token += 1
            now = time.time()
            self.lease_id = f"lease-regtest-{self.fence_token:04d}"
            self.current_executor_id = f"executor-regtest-{self.fence_token:04d}"
            self.lease_expires = now + body["lease_seconds"]
            lease_expires_at = _iso(self.lease_expires)
            grant_expires_at = _iso(max(now + 1, self.lease_expires - 30))
            execution_grant = make_execution_grant({
                "grant_id": f"grant-regtest-{self.fence_token:04d}",
                "cashout_id": self.job["cashout_id"],
                "authorization_ref": self.job["authorization_ref"],
                "terms_hash": self.job["terms_hash"],
                "network": "regtest",
                "fence_token": self.fence_token,
                "engine_id": body["engine_id"],
                "single_executor_id": self.current_executor_id,
                "lease_id": self.lease_id,
                "issued_at": _iso(now),
                "lease_expires_at": lease_expires_at,
                "expires_at": grant_expires_at,
                "server_key_id": SERVER_KEY_ID,
            })
            response = {
                "contract_version": VERSION,
                "job": self.job,
                "lease_id": self.lease_id,
                "fence_token": self.fence_token,
                "lease_expires_at": lease_expires_at,
                "execution_grant": execution_grant,
                "server_event_id": f"server-event-claim-{self.fence_token:04d}",
            }
            self.claims[key] = response
            self.state = "signing_pending"
            return response

    def renew(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            key = body["idempotency_key"]
            if key in self.renewals:
                return self.renewals[key]
            if body["lease_id"] != self.lease_id or body["fence_token"] != self.fence_token or self.lease_expires <= time.time():
                raise ReferenceHttpError(409, {"error": {"code": "stale_fence_token", "message": "Lease is not current.", "retryable": False}})
            now = time.time()
            self.lease_expires = now + body["lease_seconds"]
            execution_grant = make_execution_grant({
                "grant_id": f"grant-regtest-{self.fence_token:04d}-renew-{len(self.renewals) + 1}",
                "cashout_id": self.job["cashout_id"],
                "authorization_ref": self.job["authorization_ref"],
                "terms_hash": self.job["terms_hash"],
                "network": "regtest",
                "fence_token": self.fence_token,
                "engine_id": ENGINE_ID,
                "single_executor_id": self.current_executor_id,
                "lease_id": self.lease_id,
                "issued_at": _iso(now),
                "lease_expires_at": _iso(self.lease_expires),
                "expires_at": _iso(max(now + 1, self.lease_expires - 30)),
                "server_key_id": SERVER_KEY_ID,
            })
            response = {"contract_version": VERSION, "cashout_id": self.job["cashout_id"], "lease_id": self.lease_id, "fence_token": self.fence_token, "lease_expires_at": _iso(self.lease_expires), "execution_grant": execution_grant, "server_event_id": f"server-event-renew-{self.fence_token:04d}"}
            self.renewals[key] = response
            return response

    def event(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            event_id = body["event_id"]
            digest = hashlib.sha256(canonical_json(body)).hexdigest()
            if event_id in self.events:
                old_digest, receipt = self.events[event_id]
                if old_digest != digest:
                    raise ReferenceHttpError(409, {"error": {"code": "event_id_conflict", "message": "Event ID was reused with different content.", "retryable": False}})
                duplicate = dict(receipt)
                duplicate["duplicate"] = True
                return duplicate
            if body["lease_id"] != self.lease_id or body["fence_token"] != self.fence_token or self.lease_expires <= time.time():
                raise ReferenceHttpError(409, {"error": {"code": "stale_fence_token", "message": "Lease is not current.", "retryable": False}})
            event_type = body["event_type"]
            if event_type == "prepared":
                self.state = "signing_pending"
            elif event_type == "signed":
                self.state = "broadcast"
            elif event_type == "broadcast":
                self.state = "broadcast"
            elif event_type == "confirming":
                self.state = "completed" if body["payload"]["confirmations"] >= 6 else "confirming"
            elif event_type == "reconciliation_required":
                self.state = "reconciliation_required"
            elif event_type == "failed":
                self.state = "failed"
            elif event_type == "cancelled":
                self.state = "cancelled"
            receipt = {"contract_version": VERSION, "event_id": event_id, "accepted": True, "duplicate": False, "cashout_id": self.job["cashout_id"], "job_state": self.state, "server_event_id": f"server-event-{event_id}", "audit_hash": self._audit_hash(body), "current_fence_token": self.fence_token}
            self.events[event_id] = (digest, receipt)
            return receipt

    def observation(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            observation_id = body["observation_id"]
            if observation_id in self.observations:
                duplicate = dict(self.observations[observation_id])
                duplicate["duplicate"] = True
                return duplicate
            if body["event_type"] != "reorg_detected":
                raise ReferenceHttpError(400, {"error": {"code": "unsupported_observation", "message": "Only reorg_detected is supported.", "retryable": False}})
            self.state = "reconciliation_required"
            receipt = {"contract_version": VERSION, "event_id": observation_id, "accepted": True, "duplicate": False, "cashout_id": self.job["cashout_id"], "job_state": self.state, "server_event_id": f"server-observation-{observation_id}", "audit_hash": self._audit_hash(body), "current_fence_token": max(self.fence_token, 1)}
            self.observations[observation_id] = receipt
            return receipt

    def detail(self) -> dict[str, Any]:
        with self.lock:
            return {"contract_version": VERSION, "job": self.job, "state": self.state, "fence_token": self.fence_token, "active_lease_id": self.lease_id if self.lease_expires > time.time() else None, "reorg_monitoring": True, "last_event_id": None, "audit_cursor": "audit-regtest-current", "completed_at": _iso(time.time()) if self.state == "completed" else None}

    def approve_case(self, case_id: str) -> dict[str, Any]:
        """Test-only backend policy action; no HTTP route exposes this."""
        with self.lock:
            receipt = make_reconciliation_receipt({"receipt_id": f"receipt-{case_id}", "case_id": case_id, "cashout_id": self.job["cashout_id"], "authorization_ref": self.job["authorization_ref"], "decision": "resume", "policy_id": "btc-regtest-2of3-v1", "required_signers": 2, "received_signers": 2, "evidence_hash": EVIDENCE_HASH, "canonical_state_hash": TERMS_HASH, "approved_at": "2026-12-01T16:10:00Z", "expires_at": "2026-12-01T17:10:00Z", "network": "regtest", "server_key_id": SERVER_KEY_ID})
            self.receipts[case_id] = receipt
            return receipt


class ReferenceServer:
    """Threaded loopback HTTP server with no external network dependency."""

    def __init__(self) -> None:
        self.state = ReferenceState()
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            server_version = "ThronosV04Reference/1"

            def log_message(self, *_args: Any) -> None:
                return

            def _json(self, status: int, value: dict[str, Any]) -> None:
                raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _auth(self, body: bytes) -> None:
                headers = self.headers
                engine_id = headers.get("X-Thronos-Engine-Id")
                key_id = headers.get("X-Thronos-Key-Id")
                timestamp = headers.get("X-Thronos-Timestamp")
                nonce = headers.get("X-Thronos-Nonce")
                signature = headers.get("X-Thronos-Signature")
                if engine_id != ENGINE_ID or key_id != KEY_ID or not timestamp or not nonce or not signature:
                    raise ReferenceHttpError(401, {"error": {"code": "unauthenticated", "message": "Authentication headers are incomplete.", "retryable": False}})
                if abs(int(time.time()) - int(timestamp)) > 300:
                    raise ReferenceHttpError(401, {"error": {"code": "timestamp_out_of_window", "message": "Timestamp is outside the allowed window.", "retryable": False}})
                with state.lock:
                    if nonce in state.used_nonces:
                        raise ReferenceHttpError(401, {"error": {"code": "nonce_replay", "message": "Nonce was already used.", "retryable": False}})
                    state.used_nonces.add(nonce)
                parsed = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                query = canonical_query(dict(params))
                expected = sign_request(SECRET, timestamp, nonce, self.command, parsed.path, query, body)
                if not hmac.compare_digest(signature, expected):
                    raise ReferenceHttpError(401, {"error": {"code": "bad_signature", "message": "Signature verification failed.", "retryable": False}})

            def _body(self) -> bytes:
                length = int(self.headers.get("Content-Length", "0"))
                return self.rfile.read(length) if length else b""

            def _handle(self, fn: Any) -> None:
                try:
                    body = self._body() if self.command != "GET" else b""
                    self._auth(body)
                    self._json(200, fn(body))
                except ReferenceHttpError as exc:
                    self._json(exc.status, {"contract_version": VERSION, **exc.body})
                except Exception as exc:  # pragma: no cover - defensive fixture boundary
                    self._json(500, {"contract_version": VERSION, "error": {"code": "reference_server_error", "message": str(exc), "retryable": False}})

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if path == f"{BASE_PATH}/jobs":
                    self._handle(lambda _body: {"contract_version": VERSION, "network": "regtest", "jobs": [state.job] if state.state in {"approved", "signing_pending", "broadcast", "confirming"} else [], "next_cursor": None, "server_time": _iso(time.time())})
                    return
                if path == f"{BASE_PATH}/jobs/{state.job['cashout_id']}":
                    self._handle(lambda _body: state.detail())
                    return
                if path.startswith(f"{BASE_PATH}/reconciliation/"):
                    case_id = path[len(f"{BASE_PATH}/reconciliation/"):].split("/", 1)[0]
                    self._handle(lambda _body: state.receipts.get(case_id) or (_ for _ in ()).throw(ReferenceHttpError(404, {"error": {"code": "receipt_not_found", "message": "No receipt.", "retryable": False}})))
                    return
                self._json(404, {"contract_version": VERSION, "error": {"code": "not_found", "message": "Not found.", "retryable": False}})

            def do_POST(self) -> None:  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if not path.startswith(BASE_PATH):
                    self._json(404, {"contract_version": VERSION, "error": {"code": "not_found", "message": "Not found.", "retryable": False}})
                    return
                if path.endswith("/claim"):
                    self._handle(lambda body: state.claim(json.loads(body)))
                elif path.endswith("/lease/renew"):
                    self._handle(lambda body: state.renew(json.loads(body)))
                elif path.endswith("/events"):
                    self._handle(lambda body: state.event(json.loads(body)))
                elif path.endswith("/observations"):
                    self._handle(lambda body: state.observation(json.loads(body)))
                else:
                    self._json(404, {"contract_version": VERSION, "error": {"code": "not_found", "message": "Not found.", "retryable": False}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class ReferenceClient:
    def __init__(self, base_url: str, *, engine_id: str = ENGINE_ID, key_id: str = KEY_ID, secret: bytes = SECRET) -> None:
        self.base_url = base_url.rstrip("/")
        self.engine_id = engine_id
        self.key_id = key_id
        self.secret = secret

    def request(self, method: str, path: str, *, query: dict[str, str] | None = None, body: dict[str, Any] | None = None, nonce: str | None = None) -> dict[str, Any]:
        body_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8") if body is not None else b""
        query_text = canonical_query(query)
        url = self.base_url + path + (("?" + query_text) if query_text else "")
        timestamp = str(int(time.time()))
        nonce = nonce or uuid.uuid4().hex
        headers = {"Accept": "application/vnd.thronos.btc-payout-engine.v0.4+json", "Content-Type": "application/json", "X-Thronos-Contract": VERSION, "X-Thronos-Engine-Id": self.engine_id, "X-Thronos-Key-Id": self.key_id, "X-Thronos-Timestamp": timestamp, "X-Thronos-Nonce": nonce, "X-Thronos-Request-Id": uuid.uuid4().hex, "X-Thronos-Signature": sign_request(self.secret, timestamp, nonce, method, path, query_text, body_bytes)}
        request = urllib.request.Request(url, data=body_bytes if method != "GET" else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read())
            raise ReferenceHttpError(exc.code, payload) from exc

    def poll(self) -> dict[str, Any]:
        return self.request("GET", f"{BASE_PATH}/jobs", query={"limit": "50", "state": "approved,signing_pending"})

    def claim(self, key: str = "claim-regtest-0001") -> dict[str, Any]:
        return self.request("POST", f"{BASE_PATH}/jobs/{sample_job()['cashout_id']}/claim", body={"contract_version": VERSION, "engine_id": self.engine_id, "lease_seconds": 60, "idempotency_key": key})

    def renew(self, claim: dict[str, Any], key: str = "renew-regtest-0001") -> dict[str, Any]:
        return self.request("POST", f"{BASE_PATH}/jobs/{sample_job()['cashout_id']}/lease/renew", body={"contract_version": VERSION, "lease_id": claim["lease_id"], "fence_token": claim["fence_token"], "lease_seconds": 60, "idempotency_key": key})

    def event(self, claim: dict[str, Any], event_id: str, event_type: str = "prepared") -> dict[str, Any]:
        payload = {"prepared_at": "2026-12-01T15:00:30Z", "unsigned_tx_sha256": "sha256:66024bccec669852529f41d625710fe945bb23b4c082e4fa73e04643e9a454aa", "input_count": 1, "output_count": 2, "signer_policy_id": "btc-regtest-2of3-v1"}
        return self.request("POST", f"{BASE_PATH}/jobs/{sample_job()['cashout_id']}/events", body={"contract_version": VERSION, "event_id": event_id, "event_type": event_type, "cashout_id": sample_job()["cashout_id"], "authorization_ref": sample_job()["authorization_ref"], "lease_id": claim["lease_id"], "fence_token": claim["fence_token"], "terms_hash": TERMS_HASH, "observed_at": "2026-12-01T15:00:30Z", "payload": payload})

    def observe_reorg(self, observation_id: str = "observation-regtest-0001") -> dict[str, Any]:
        return self.request("POST", f"{BASE_PATH}/jobs/{sample_job()['cashout_id']}/observations", body={"contract_version": VERSION, "observation_id": observation_id, "event_type": "reorg_detected", "cashout_id": sample_job()["cashout_id"], "authorization_ref": sample_job()["authorization_ref"], "terms_hash": TERMS_HASH, "observed_at": "2026-12-01T16:01:00Z", "payload": {"observation_id": observation_id, "txid": TXID, "previous_block_hash": "33" * 32, "canonical_block_hash": "44" * 32, "previous_height": 126, "canonical_height": 126, "evidence_hashes": [EVIDENCE_HASH]}})

    def detail(self) -> dict[str, Any]:
        return self.request("GET", f"{BASE_PATH}/jobs/{sample_job()['cashout_id']}")

    def receipt(self, case_id: str) -> dict[str, Any]:
        return self.request("GET", f"{BASE_PATH}/reconciliation/{case_id}/receipt")


class ReferenceSigner:
    """A fail-closed signer boundary simulation; it never touches Bitcoin."""

    def __init__(self, state: ReferenceState) -> None:
        self.state = state

    def broadcast(self, grant: dict[str, Any], raw_tx_sha256: str) -> str:
        with self.state.lock:
            try:
                verify_execution_grant(grant, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id=ENGINE_ID, current_fence_token=self.state.fence_token, expected_executor_id=self.state.current_executor_id, now=_iso(time.time()))
                result = self.state.grant_guard.consume(grant, raw_tx_sha256, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id=ENGINE_ID, current_fence_token=self.state.fence_token, expected_executor_id=self.state.current_executor_id, now=_iso(time.time()))
                if result == "duplicate":
                    raise PermissionError("execution grant already consumed")
            except Exception as exc:
                raise PermissionError("stale, invalid or already-consumed execution grant") from exc
            return TXID
