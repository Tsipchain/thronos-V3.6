"""Mutually authenticated, read-only journal high water endpoint for witness boot."""
import hashlib
import ipaddress
import re
import socket
import ssl
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from services.m1_s1_witness import M1HttpsWitnessClient
from thronos_regtest_settlement.recovery import _local_checkpoint
from thronos_regtest_settlement.security import canonical_json, strict_json
from thronos_regtest_settlement.workflow import make_registry
from .health import checkpoint_valid, check_pending, readonly, require, schema_digest, JOURNAL_SCHEMA_SHA256


def local_checkpoint(cfg):
    require(cfg.get("network") == "regtest" and cfg.get("epoch") == 1, "SCOPE_INVALID")
    require(schema_digest(cfg["journal_file"]) == JOURNAL_SCHEMA_SHA256, "JOURNAL_SCHEMA_MISMATCH")
    registry = make_registry(cfg)
    with closing(readonly(cfg["journal_file"])) as db:
        cp, _ = _local_checkpoint(db)
        check_pending(db, cfg, registry, cp)
    checkpoint_valid(cp, cfg, registry)
    from pathlib import Path
    anchor = strict_json(Path(str(cfg["journal_file"]) + ".anchor.json").read_bytes())
    keys = ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash",
            "authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash")
    require(anchor == {key: cp[key] for key in keys}, "LOCAL_ANCHOR_MISMATCH")
    return cp


class JournalPeerClient(M1HttpsWitnessClient):
    _GET_PATHS = {"/v1/local-checkpoint", "/v1/chain-high-water"}
    _POST_PATHS = set()

    def read(self):
        response = self._request("GET", "/v1/local-checkpoint")
        require(isinstance(response.get("checkpoint"), dict), "PEER_INVALID")
        return response["checkpoint"]

    def read_tip(self):
        response = self._request("GET", "/v1/chain-high-water")
        require(isinstance(response.get("anchor"), dict), "PEER_INVALID")
        return response["anchor"]


def start_peer(cfg):
    local_checkpoint(cfg)
    c = cfg["peer_server"]
    address = ipaddress.ip_address(c["address"])
    require(address.is_private and not address.is_unspecified and not address.is_multicast, "PEER_BIND_INVALID")
    pin = c["client_sha256"]
    require(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin), "PEER_PIN_INVALID")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(c["cert"], c["key"])
    context.load_verify_locations(cafile=c["ca_file"])
    context.verify_mode = ssl.CERT_REQUIRED

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            cert = self.connection.getpeercert(binary_form=True)
            if self.path not in ("/v1/local-checkpoint", "/v1/chain-high-water") or not cert or hashlib.sha256(cert).hexdigest() != pin:
                self.send_error(403)
                return
            try:
                if self.path == "/v1/chain-high-water":
                    from .tip import current_anchor
                    data = canonical_json({"ok": True, "anchor": current_anchor(cfg)})
                else:
                    data = canonical_json({"ok": True, "checkpoint": local_checkpoint(cfg)})
            except Exception:
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if address.version == 6 else socket.AF_INET

        def get_request(self):
            sock, remote = self.socket.accept()
            try:
                sock.settimeout(5)
                return context.wrap_socket(sock, server_side=True), remote
            except BaseException:
                sock.close()
                raise

        def handle_error(self, *args):
            pass

    server = Server((str(address), int(c["port"])), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
