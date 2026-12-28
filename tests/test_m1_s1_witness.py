import hashlib
import json
import ssl
import threading
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from services.m1_s1_witness import M1HttpsWitnessClient, M1WitnessError
from thronos_regtest_settlement.security import canonical_json
from thronos_regtest_settlement.witness import SQLiteWitness, build_witness_server
from services.settlement_intent_m1 import WitnessCheckpoint


def _hash(value):
    return hashlib.sha256(value).hexdigest()


def _breaker(version, previous, *, state="closed", changed_at=1_800_000_000):
    payload = {
        "domain": "thronos/m1/circuit-breaker/v1", "state": state,
        "version": version, "changed_at": changed_at, "expires_at": changed_at + 90,
        "previous_digest": previous, "reason": "witness persistence vector", "signatures": [],
    }
    body = {key: value for key, value in payload.items() if key != "signatures"}
    return {"version": version, "digest": _hash(canonical_json(body)), "payload": payload}


def _key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                             serialization.NoEncryption())


def _cert(subject_cn, public_key, issuer, issuer_key, *, ca=False, server=False):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject_cn)])
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer.subject if issuer else subject)
               .public_key(public_key).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2)))
    builder = builder.add_extension(x509.BasicConstraints(ca=ca, path_length=1 if ca else None), critical=True)
    issuer_public = issuer.public_key() if issuer else public_key
    builder = (builder.add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_public), critical=False)
               .add_extension(x509.KeyUsage(not ca, False, False, False, False, ca, ca, False, False), critical=True))
    if server:
        builder = builder.add_extension(x509.SubjectAlternativeName([
            x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1")),
        ]), critical=False)
        builder = builder.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    elif not ca:
        builder = builder.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


def test_m1_witness_namespaces_persist_and_reject_registry_rollback(tmp_path):
    path = tmp_path / "witness.sqlite3"
    witness = SQLiteWitness(path)
    assert witness.m1_read_registry_state() is None
    assert witness.m1_read_circuit_breaker() is None

    root = "1" * 64
    first_registry = {"revision": 1, "digest": "2" * 64, "root_fingerprint": root, "previous_digest": "0" * 64}
    assert witness.m1_compare_and_set_registry(None, first_registry)
    breaker1 = _breaker(1, "0" * 64)
    assert witness.m1_compare_and_set_circuit_breaker(None, breaker1)
    witness.db.close()

    restarted = SQLiteWitness(path)
    assert restarted.m1_read_registry_state() == first_registry
    assert restarted.m1_read_circuit_breaker() == breaker1
    second_registry = {"revision": 2, "digest": "3" * 64, "root_fingerprint": root, "previous_digest": first_registry["digest"]}
    assert restarted.m1_compare_and_set_registry(first_registry, second_registry)
    assert not restarted.m1_compare_and_set_registry(first_registry, first_registry)

    substituted_root = {"revision": 3, "digest": "4" * 64, "root_fingerprint": "5" * 64, "previous_digest": second_registry["digest"]}
    with pytest.raises(Exception, match="monotonically"):
        restarted.m1_compare_and_set_registry(second_registry, substituted_root)
    assert restarted.m1_read_registry_state() == second_registry


def test_m1_witness_circuit_breaker_is_monotonic_and_replay_safe(tmp_path):
    witness = SQLiteWitness(tmp_path / "witness.sqlite3")
    first = _breaker(1, "0" * 64)
    assert witness.m1_compare_and_set_circuit_breaker(None, first)
    assert witness.m1_compare_and_set_circuit_breaker(first, first)
    changed_same_version = _breaker(1, "0" * 64, changed_at=1_800_000_001)
    with pytest.raises(Exception, match="advance monotonically"):
        witness.m1_compare_and_set_circuit_breaker(first, changed_same_version)
    second = _breaker(2, first["digest"], state="open", changed_at=1_800_000_001)
    assert witness.m1_compare_and_set_circuit_breaker(first, second)
    stale = _breaker(3, first["digest"], changed_at=1_800_000_002)
    with pytest.raises(Exception, match="advance monotonically"):
        witness.m1_compare_and_set_circuit_breaker(second, stale)
    assert witness.m1_read_circuit_breaker() == second


def test_m1_client_rejects_credentials_and_execution_namespace():
    with pytest.raises(M1WitnessError, match="m1_witness_url_invalid"):
        M1HttpsWitnessClient("https://user:secret@example.invalid", ca_file="missing", ca_sha256="0" * 64,
                             server_cert_sha256="1" * 64, client_cert="missing", client_key="missing")
    client = M1HttpsWitnessClient.__new__(M1HttpsWitnessClient)
    with pytest.raises(M1WitnessError, match="m1_witness_endpoint_forbidden"):
        client._request("POST", "/v1/checkpoint", {})


def test_tls13_mtls_witness_round_trip_and_execution_namespace_is_separate(tmp_path):
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_cert = _cert("THRONOS test M1 CA", ca_key.public_key(), None, ca_key, ca=True)
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_cert = _cert("localhost", server_key.public_key(), ca_cert, ca_key, server=True)
    client_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    client_cert = _cert("thronos-m1-evidence-monitor", client_key.public_key(), ca_cert, ca_key)
    wrong_client_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong_client_cert = _cert("thronos-m1-evidence-monitor", wrong_client_key.public_key(), ca_cert, ca_key)

    paths = {
        "ca": tmp_path / "ca.pem", "server_cert": tmp_path / "server.pem",
        "server_key": tmp_path / "server.key", "client_cert": tmp_path / "client.pem",
        "client_key": tmp_path / "client.key", "wrong_cert": tmp_path / "wrong.pem",
        "wrong_key": tmp_path / "wrong.key",
    }
    paths["ca"].write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    paths["server_cert"].write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    paths["server_key"].write_bytes(_key_pem(server_key))
    paths["client_cert"].write_bytes(client_cert.public_bytes(serialization.Encoding.PEM))
    paths["client_key"].write_bytes(_key_pem(client_key))
    paths["wrong_cert"].write_bytes(wrong_client_cert.public_bytes(serialization.Encoding.PEM))
    paths["wrong_key"].write_bytes(_key_pem(wrong_client_key))

    client_pin = _hash(client_cert.public_bytes(serialization.Encoding.DER))
    witness = build_witness_server(
        str(tmp_path / "witness.sqlite3"), "127.0.0.1", 0,
        str(paths["server_cert"]), str(paths["server_key"]), str(paths["ca"]),
        expected_m1_client_cn="thronos-m1-evidence-monitor", expected_m1_client_sha256=client_pin,
    )
    thread = threading.Thread(target=witness.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"https://127.0.0.1:{witness.server_address[1]}"
        common = dict(base_url=url, ca_file=paths["ca"], ca_sha256=_hash(paths["ca"].read_bytes()),
                      server_cert_sha256=_hash(server_cert.public_bytes(serialization.Encoding.DER)))
        client = M1HttpsWitnessClient(**common, client_cert=paths["client_cert"], client_key=paths["client_key"])
        assert client.read_m1_registry_state() is None
        registry_state = {"revision": 1, "digest": "2" * 64, "root_fingerprint": "3" * 64,
                          "previous_digest": "0" * 64}
        # Remote control writes must carry independently verified signatures.
        with pytest.raises(M1WitnessError, match="m1_witness_rejected"):
            client.compare_and_set_m1_registry(None, registry_state)
        assert client.read_m1_registry_state() is None
        breaker = _breaker(1, "0" * 64)
        with pytest.raises(M1WitnessError, match="m1_witness_rejected"):
            client.compare_and_set_m1_circuit_breaker(None, breaker)
        assert client.read_m1_circuit_breaker() is None
        cp = WitnessCheckpoint(1, "4" * 64, 137, "5" * 64, "6" * 64)
        assert client.compare_and_advance_batch({"observer-1": None}, {"observer-1": cp}, proposal_hash="6" * 64)
        assert client.read_checkpoint("observer-1") == cp
        assert client.source_ids() == ("observer-1",)
        with pytest.raises(M1WitnessError, match="m1_witness_endpoint_forbidden"):
            client._request("GET", "/v1/checkpoint")

        wrong = M1HttpsWitnessClient(**common, client_cert=paths["wrong_cert"], client_key=paths["wrong_key"])
        with pytest.raises(M1WitnessError, match="m1_witness_rejected"):
            wrong.read_m1_registry_state()
    finally:
        witness.shutdown()
        witness.server_close()
        thread.join(timeout=5)
