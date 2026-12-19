"""Interactive, disposable-only approval and cancellation. No stdin bypass."""
import hashlib
import json
import os
from pathlib import Path
import queue
import threading
import time
from urllib.error import HTTPError, URLError

FORBIDDEN = {"walletpassphrase", "walletpassphrasechange", "walletlock", "encryptwallet",
             "importprivkey", "importwallet", "dumpprivkey", "sendmany", "send"}
MANUAL = {"createwallet", "loadwallet", "generatetoaddress", "generateblock", "invalidateblock",
          "getnewaddress", "sendtoaddress", "walletprocesspsbt", "finalizepsbt", "sendrawtransaction",
          "operator-approval", "authority-grant", "breaker-transition"}
SESSION_SECONDS = 1800
APPROVAL_SECONDS = 180
HEARTBEAT_SECONDS = 2
CONTROL_READ_SECONDS = 30
CONTROL_STAGES = frozenset({"clock", "register", "ticket", "signed", "confirm", "breaker",
    "reorg", "witness-down", "witness-up", "restart-host", "observe-one", "reconfirm", "finish", "abort"})
SAFE_CODES = frozenset({"SESSION_CANCELLED", "SESSION_EXPIRED", "DUPLICATE_REGISTER",
    "REQUEST_IN_PROGRESS", "OPERATOR_DECLINED", "APPROVAL_TIMEOUT", "TERMINAL_REQUIRED",
    "PEER_DISCONNECTED", "INVALID_REQUEST", "REQUEST_FAILED", "HTTP_REJECTED", "NETWORK_TIMEOUT",
    "NETWORK_ERROR", "GRANT_EXPIRED", "EVIDENCE_EXPIRED", "CONTRACT_REJECTED", "INTERNAL_ERROR",
    "M2_PRIVATE_PAIR_A_CONFIG_INVALID", "M2_PRIVATE_PORT_INVALID", "M2_PRIVATE_DB_REQUIRED",
    "M2_PRIVATE_CA_PIN_INVALID", "M2_PRIVATE_CLIENT_PIN_INVALID", "M2_PRIVATE_CA_PIN_MISMATCH",
    "M2_ROOT_PIN_INVALID", "M2_ROOT_ENCODING_INVALID", "M2_ROOT_PIN_MISMATCH",
    "M2_INDEPENDENT_VERIFICATION_REJECTED", "M2_WITNESS_ADMISSION_REJECTED",
    "INDEPENDENT_CHECKPOINT_DIVERGENCE",
    # Fixed, non-sensitive observer/policy codes. Never forward exception text.
    "bitcoin_observer_unavailable", "bitcoin_network_or_sync_invalid",
    "evidence_publication_failed_closed", "reserve_scan_stale_or_incomplete",
    "reserve_scan_input_not_in_domain", "reserve_scan_input_mismatch",
    "reserve_scan_total_mismatch", "reserve_scan_outpoint_invalid",
    "EVIDENCE_SOURCE_UNAVAILABLE", "EVIDENCE_SOURCE_DISAGREEMENT", "EVIDENCE_STALE",
    "EVIDENCE_SOURCE_THRESHOLD_NOT_MET", "M1_V3_DURABLE_ACK_REQUIRED",
    "M1_V3_RECOVERY_REQUIRED", "CIRCUIT_BREAKER_STALE"})

class AcceptanceError(RuntimeError):
    def __init__(self, code):
        self.code = code if isinstance(code,str) and code in SAFE_CODES else "INTERNAL_ERROR"
        super().__init__(self.code)

def diagnostic(stage, exc):
    """Fixed vocabulary only; never stringify an arbitrary exception or request."""
    stage = stage.lstrip("/") if isinstance(stage, str) else ""
    if stage not in CONTROL_STAGES and stage not in {"execution", "host", "client", "approval", "ticket-observer", "ticket-proposal"}:
        stage = "unknown"
    if isinstance(exc, AcceptanceError):
        category, code = "AcceptanceError", exc.code
    elif isinstance(exc, HTTPError):
        category, code = "HTTPError", "HTTP_REJECTED"
    elif isinstance(exc, TimeoutError) or (isinstance(exc,URLError) and isinstance(exc.reason,TimeoutError)):
        category, code = "TimeoutError", "NETWORK_TIMEOUT"
    elif isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
        category, code = "ConnectionError", "PEER_DISCONNECTED"
    elif isinstance(exc, (URLError, OSError)):
        category, code = "NetworkError", "NETWORK_ERROR"
    elif isinstance(getattr(exc, "code", None), str) and exc.code in SAFE_CODES:
        category, code = "ContractError", exc.code
    elif hasattr(exc, "code"):
        category, code = "ContractError", "CONTRACT_REJECTED"
    elif isinstance(exc, (RuntimeError, ValueError, AssertionError, KeyError)):
        category, code = "ValidationError", "REQUEST_FAILED"
    elif isinstance(exc, KeyboardInterrupt):
        category, code = "OperatorInterrupt", "SESSION_CANCELLED"
    else:
        category, code = "InternalError", "INTERNAL_ERROR"
    result = dict(stage=stage, category=category, code=code)
    # Accept only fixed labels, even if an untrusted exception has this attribute.
    detail = getattr(exc, "diagnostic", None)
    phases = {"snapshot", "remote_read", "outbox_validation", "commit", "confirm", "acknowledge", "unknown"}
    reasons = {"unexpected", "invalid_state", "os_error", "sqlite_busy", "sqlite_locked",
        "sqlite_corrupt", "sqlite_readonly", "sqlite_cannot_open", "sqlite_error",
        "m1_witness_unavailable", "m1_witness_rejected", "m1_witness_cas_conflict",
        "m1_witness_server_pin_mismatch", "m1_witness_tls_unavailable",
        "m1_witness_response_invalid", "m1_witness_response_too_large", "m1_witness_endpoint_forbidden"}
    transports = {"none", "certificate_verification", "tls", "timeout", "socket"}
    if (code == "M1_V3_RECOVERY_REQUIRED" and isinstance(detail, dict)
            and all(isinstance(detail.get(k), str) for k in ("phase", "reason", "transport"))
            and detail.get("phase") in phases and detail.get("reason") in reasons
            and detail.get("transport") in transports):
        result["recovery"] = {key: detail[key] for key in ("phase", "reason", "transport")}
    return result

def report(stage, exc):
    print("ACCEPTANCE DIAGNOSTIC:", json.dumps(diagnostic(stage, exc), sort_keys=True), flush=True)

class Cancellation:
    def __init__(self, folder=None, *, seconds=SESSION_SECONDS):
        self.marker = None if folder is None else Path(folder) / "acceptance-cancelled"
        self.deadline = time.monotonic() + seconds
        self.event = threading.Event()
        self.lock = threading.RLock()
        self.code = "SESSION_CANCELLED"

    def cancel(self, code="SESSION_CANCELLED"):
        with self.lock:
            if not self.event.is_set():
                self.code = code if isinstance(code,str) and code in SAFE_CODES else "SESSION_CANCELLED"
                self.event.set()
                if self.marker is not None:
                    self.marker.touch(exist_ok=True)

    def check(self):
        if time.monotonic() >= self.deadline:
            self.cancel("SESSION_EXPIRED")
        if self.event.is_set() or (self.marker is not None and self.marker.exists()):
            raise AcceptanceError(self.code)

_active = Cancellation()
def configure(folder, *, seconds=SESSION_SECONDS):
    global _active
    _active = Cancellation(folder, seconds=seconds)
    _active.check()
    return _active

def check_active():
    _active.check()

class RequestGate:
    """Single control operation at a time; registration is consumed on entry."""
    def __init__(self, cancellation):
        self.cancellation = cancellation
        self.lock = threading.Lock()
        self.active = False
        self.registered = False
        self.finished = False

    def begin(self, stage):
        with self.lock:
            self.cancellation.check()
            if stage == "register" and self.registered:
                raise AcceptanceError("DUPLICATE_REGISTER")
            if self.active or self.finished:
                raise AcceptanceError("REQUEST_IN_PROGRESS")
            if stage not in CONTROL_STAGES or stage == "abort":
                raise AcceptanceError("INVALID_REQUEST")
            if stage == "register":
                self.registered = True
            self.active = True

    def complete(self, stage):
        with self.lock:
            self.cancellation.check()
            self.active = False
            if stage == "finish":
                self.finished = True

def read_approval(phrase, operation, summary, *, deadline=None):
    """A cancelled prompt cannot authorize a later action.

    The terminal reader is daemon-only; cancellation exits the disposable
    process rather than reusing a console with an outstanding blocking read.
    """
    inp, out = ("CONIN$", "CONOUT$") if os.name == "nt" else ("/dev/tty", "/dev/tty")
    result = queue.Queue(maxsize=1)
    def read():
        try:
            with open(inp, "r", encoding="utf-8") as reader, open(out, "w", encoding="utf-8") as writer:
                writer.write("Disposable Regtest action: " + operation + " " + summary + "\nType exactly: " + phrase + "\n")
                writer.flush()
                result.put(reader.readline().rstrip("\r\n"))
        except OSError:
            result.put(AcceptanceError("TERMINAL_REQUIRED"))
    check_active()
    end = time.monotonic() + APPROVAL_SECONDS
    if deadline is not None:
        end = min(end, deadline)
    try:
        if end <= time.monotonic():raise AcceptanceError("APPROVAL_TIMEOUT")
        threading.Thread(target=read, daemon=True).start()
        while True:
            check_active()
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise AcceptanceError("APPROVAL_TIMEOUT")
            try:
                answer = result.get(timeout=min(.1, remaining))
                break
            except queue.Empty:
                pass
        check_active()
        if time.monotonic() >= end:
            raise AcceptanceError("APPROVAL_TIMEOUT")
        if isinstance(answer, AcceptanceError):
            raise answer
        if answer != phrase:
            raise AcceptanceError("OPERATOR_DECLINED")
    except (AcceptanceError, KeyboardInterrupt):
        _active.cancel()
        raise

def confirm(operation, arguments, summary="", *, deadline=None):
    check_active()
    if operation in FORBIDDEN:
        raise AcceptanceError("INVALID_REQUEST")
    if operation not in MANUAL:
        return
    raw = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str).encode()
    token = hashlib.sha256(operation.encode() + b"\n" + raw).hexdigest()[:16]
    phrase = "APPROVE REGTEST " + operation + " " + token
    read_approval(phrase, operation, summary, deadline=deadline)
