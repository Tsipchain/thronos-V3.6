"""Dedicated M2 Regtest admission transport. No execution or M1 writer routes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import sqlite3
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import HTTPSHandler

from services.m1_verified_coordinator import _PinnedHTTPSConnection
from services.settlement_intent_m1 import M1Error, load_local_pinned_settlement_policy, _canonical, _require_hash
from thronos_regtest_settlement.security import ContractError, strict_json
from thronos_regtest_settlement.witness import SQLiteWitness

# Pin the exact canonical role-to-address mapping without publishing host
# addresses in the repository. The original loopback client remains default.
PAIR_A_LINK_SHA256 = "244832d05b530ac1af0a142366d452b9cd3c2622d46fd8074fecb2e3f98a431b"
ADMISSION_PATH = "/m2/v1/committed-admission"

def validate_pair_a(link):
    if (type(link) is not dict or set(link) != {"server_ip", "client_ip"}
            or any(type(value) is not str for value in link.values())
            or not hmac.compare_digest(hashlib.sha256(_canonical(link)).hexdigest(), PAIR_A_LINK_SHA256)):
        raise M1Error("M2_PRIVATE_PAIR_A_CONFIG_INVALID")
    a,b = (ipaddress.ip_address(link[k]) for k in ("server_ip","client_ip"))
    n=ipaddress.ip_network(str(a)+"/30",strict=False)
    if a not in list(n.hosts()) or b not in list(n.hosts()) or a==b:
        raise M1Error("M2_PRIVATE_PAIR_A_CONFIG_INVALID")
    return str(a),str(b)

class PairAPinnedHTTPSHandler(HTTPSHandler):
    """Pin TLS1.3 server cert, and bind to the exact local signer address."""
    def __init__(self, context, server_pin, source_ip):
        super().__init__(context=context)
        self.server_pin=server_pin
        self.source_ip=source_ip
    def https_open(self, request):
        def factory(host, **kwargs):
            return _PinnedHTTPSConnection(host, server_pin=self.server_pin,
                        source_address=(self.source_ip,0), **kwargs)
        return self.do_open(factory,request,context=self._context)

class AdmissionReadStore(SQLiteWitness):
    """Reuse the actual independent verifier against a SQLite read-only URI.

    No legacy SQLiteWitness initializer, no schema creation, no CAS. WAL
    readers see the live committed snapshot (not immutable=1). A missing or
    incompatible database fails instead of creating one.
    """
    def __init__(self, database):
        self.path=Path(database).resolve(strict=True)
        if not self.path.is_file():
            raise ContractError("M2_PRIVATE_DB_REQUIRED","existing M1 archive required")
        self.lock=threading.RLock()
        self.db=sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,timeout=5,
                              isolation_level=None,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        try:
            self.db.execute("PRAGMA query_only=ON")
            for table in ("m1_evidence_commit_receipts","m1_evidence_commit_requests",
                          "m1_evidence_commit_history","m1_evidence_checkpoints",
                          "m1_registry_state","m1_circuit_breaker_state"):
                self.db.execute("SELECT 1 FROM "+table+" LIMIT 0")
        except BaseException:
            self.db.close(); raise

def _make_server(*, address, peer, port, cert, key, client_ca, client_ca_sha256,
                 expected_client_sha256, expected_client_cn,
                 handler_type, store=None):
    """Internal TLS server constructor, shared only by the disposable harness."""
    _require_hash(client_ca_sha256,"M2_PRIVATE_CA_PIN_INVALID")
    _require_hash(expected_client_sha256,"M2_PRIVATE_CLIENT_PIN_INVALID")
    ca=Path(client_ca).read_bytes()
    if not hmac.compare_digest(hashlib.sha256(ca).hexdigest(),client_ca_sha256):
        raise ContractError("M2_PRIVATE_CA_PIN_MISMATCH","client CA pin mismatch")
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version=tls.maximum_version=ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(certfile=str(cert),keyfile=str(key))
    tls.load_verify_locations(cadata=ca.decode("ascii"))
    tls.verify_mode=ssl.CERT_REQUIRED

    class Managed(ThreadingHTTPServer):
        daemon_threads=False
        block_on_close=True
        allow_reuse_address=False
        def get_request(self):
            sock, remote=super().get_request()
            # Reject the source before TLS handshake. Do not accept another
            # VM or wildcard endpoint.
            if remote[0]!=peer:
                sock.close()
                raise OSError("private peer rejected")
            sock.settimeout(8)
            return sock,remote
        def process_request_thread(self, request, client_address):
            # Perform TLS inside the per-connection worker, not accept loop.
            try:
                request=tls.wrap_socket(request,server_side=True)
                super().process_request_thread(request,client_address)
            except (OSError,ssl.SSLError):
                request.close()
        def handle_error(self,request,client_address):
            import sys
            if isinstance(sys.exc_info()[1], OSError):
                return
            super().handle_error(request,client_address)
        def verify_request(self,request,client_address):
            return client_address[0]==peer
        def server_close(self):
            super().server_close()
            if store is not None:
                with store.lock:
                    store.db.close()

    class Authorized(handler_type):
        def authorized(self):
            if self.client_address[0]!=peer or self.connection.version()!="TLSv1.3":
                return False
            der=self.connection.getpeercert(binary_form=True)
            if not der or not hmac.compare_digest(hashlib.sha256(der).hexdigest(),expected_client_sha256):
                return False
            names=[v for group in self.connection.getpeercert().get("subject",())
                   for k,v in group if k=="commonName"]
            return names==[expected_client_cn]
    server=Managed((address,port),Authorized)
    server._admission_store=store
    return server

def build_pair_a_admission_server(*, private_link, port, database, cert, key,
                                  client_ca, client_ca_sha256,
                                  expected_client_sha256,
                                  policy_path, policy_fingerprint, root_public_key_b64,
                                  root_fingerprint):
    """Only one fixed private listener; no wallet, journal, or writer access."""
    address,peer=validate_pair_a(private_link)
    if type(port) is not int or not 1<=port<=65535 or port==9443:
        raise ContractError("M2_PRIVATE_PORT_INVALID","separate admission port required")
    _require_hash(root_fingerprint,"M2_ROOT_PIN_INVALID")
    try:
        root=base64.b64decode(root_public_key_b64,validate=True)
    except (ValueError,TypeError) as exc:
        raise ContractError("M2_ROOT_ENCODING_INVALID","root key encoding invalid") from exc
    if len(root)!=32 or not hmac.compare_digest(hashlib.sha256(root).hexdigest(),root_fingerprint):
        raise ContractError("M2_ROOT_PIN_MISMATCH","governance root pin mismatch")
    provider=load_local_pinned_settlement_policy(policy_path,independently_pinned_fingerprint=policy_fingerprint)
    store=AdmissionReadStore(database)

    class Handler(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.0"
        def log_message(self,*args): pass
        def reply(self,status,result):
            raw=_canonical(result)
            if len(raw)>2*1048576:
                status,raw=500,b'{"ok":false,"code":"M2_RESPONSE_TOO_LARGE"}'
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(raw)))
            self.send_header("Connection","close")
            self.end_headers();self.wfile.write(raw)
            self.close_connection=True
        def do_GET(self):
            self.reply(403,{"ok":False,"code":"M2_PRIVATE_ROUTE_FORBIDDEN"})
        def do_POST(self):
            if not self.authorized():
                self.reply(403,{"ok":False,"code":"M2_READER_IDENTITY_INVALID"});return
            if self.path!=ADMISSION_PATH:
                self.reply(403,{"ok":False,"code":"M2_PRIVATE_ROUTE_FORBIDDEN"});return
            lengths=self.headers.get_all("Content-Length",[])
            if (self.headers.get("Transfer-Encoding") is not None or len(lengths)!=1
                    or not re.fullmatch(r"[1-9][0-9]{0,3}", lengths[0])
                    or int(lengths[0])>4096
                    or self.headers.get_content_type()!="application/json"):
                self.reply(400,{"ok":False,"code":"M2_ADMISSION_QUERY_INVALID"});return
            try:
                raw=self.rfile.read(int(lengths[0]))
                if len(raw)!=int(lengths[0]): raise ValueError("short body")
                query=strict_json(raw)
                if type(query) is not dict or set(query)!={"proposal_hash","request_digest","nonce"}:
                    raise ValueError("invalid query fields")
                result=store.m1_read_current_committed_proposal(**query,policy_provider=provider,
                   root_public_key_b64=root_public_key_b64,pinned_root_fingerprint=root_fingerprint)
            except (ContractError,M1Error,ValueError,TypeError,KeyError,sqlite3.Error,OSError):
                self.reply(403,{"ok":False,"code":"M2_COMMITTED_ADMISSION_REJECTED"});return
            self.reply(200,{"ok":True,"admission":result})
    try:
        return _make_server(address=address,peer=peer,port=port,cert=cert,key=key,
                           client_ca=client_ca,client_ca_sha256=client_ca_sha256,
                           expected_client_sha256=expected_client_sha256,
                           expected_client_cn="thronos-m2-admission-reader",
                           handler_type=Handler,store=store)
    except BaseException:
        store.db.close();raise
