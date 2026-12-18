"""Pinned, read-only mTLS access to the existing witness."""
import hashlib
import re
from contextlib import closing

from services.m1_s1_witness import M1HttpsWitnessClient
from thronos_regtest_settlement.witness import read_checkpoint_readonly
from thronos_regtest_settlement.security import strict_json
from .health import readonly


class ReadOnlyWitnessClient(M1HttpsWitnessClient):
    _GET_PATHS = M1HttpsWitnessClient._GET_PATHS | {"/v1/checkpoint"}
    _POST_PATHS = set()

    def read(self):
        result = self._request("GET", "/v1/checkpoint")
        if result.get("state") != "initialized" or not isinstance(result.get("checkpoint"), dict):
            raise ValueError("witness not initialized")
        return result["checkpoint"]


def restrict_reader(server, database, fingerprint):
    """Keep the original witness handler for other identities; deny reader writes."""
    if not isinstance(fingerprint, str) or not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("reader pin invalid")
    base = server.RequestHandlerClass

    class Handler(base):
        def reader(self):
            cert = self.connection.getpeercert(binary_form=True)
            return bool(cert and hashlib.sha256(cert).hexdigest() == fingerprint)

        def do_GET(self):
            if not self.reader():
                return super().do_GET()
            if self.path == "/v1/checkpoint":
                return self._write(200, {"ok": True, "state": "initialized",
                                         "checkpoint": read_checkpoint_readonly(database)})
            queries = {
                "/m1/v1/registry": ("SELECT revision,digest,root_fingerprint,previous_digest FROM m1_registry_state WHERE id=1", False),
                "/m1/v1/circuit-breaker": ("SELECT version,digest,payload_json FROM m1_circuit_breaker_state WHERE id=1", True),
            }
            if self.path not in queries:
                return self._write(404, {"ok": False})
            query, breaker = queries[self.path]
            with closing(readonly(database)) as db:
                row = db.execute(query).fetchone()
                state = dict(row) if row else None
            if state and breaker:
                state["payload"] = strict_json(state.pop("payload_json"))
            return self._write(200, {"ok": True, "state": state})

        def do_POST(self):
            if self.reader():
                return self._write(403, {"ok": False})
            return super().do_POST()

    server.RequestHandlerClass = Handler
    return server
