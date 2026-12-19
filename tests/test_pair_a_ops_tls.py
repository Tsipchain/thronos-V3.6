"""Loopback-only TLS tests with ephemeral certificates; no operational credentials."""
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import pytest

import pair_a_ops.health as health
import pair_a_ops.peer as peer
from services.m1_s1_witness import M1WitnessError
from test_regtest_fresh_genesis_v0550 import _registry, _authorization, _initialize, _config


def certificates(root):
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-ca")])
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(ca_ski, critical=False)
          .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
          .sign(ca_key, hashes.SHA256()))
    (root / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    for role, usage in (("server", ExtendedKeyUsageOID.SERVER_AUTH), ("client", ExtendedKeyUsageOID.CLIENT_AUTH)):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, role)])
        builder = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
                   .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
                   .add_extension(x509.ExtendedKeyUsage([usage]), critical=False))
        if role == "server":
            builder = builder.add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        cert = builder.sign(ca_key, hashes.SHA256())
        (root / (role + ".pem")).write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (root / (role + ".key")).write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return ca


def pin(path):
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def test_peer_requires_pinned_mtls_and_exposes_only_checkpoint(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch)
    witness, journal = _initialize(tmp_path, registry, keys, _authorization(registry, keys))
    journal.close()
    monkeypatch.setattr(peer, "make_registry", lambda _: registry)
    cfg = _config(tmp_path)
    cfg.update(network="regtest", epoch=1)
    certificates(tmp_path)
    cfg["peer_server"] = {"address": "127.0.0.1", "port": 0, "cert": str(tmp_path / "server.pem"),
                          "key": str(tmp_path / "server.key"), "ca_file": str(tmp_path / "ca.pem"),
                          "client_sha256": pin(tmp_path / "client.pem")}
    server = peer.start_peer(cfg)
    try:
        args = {"base_url": "https://127.0.0.1:" + str(server.server_address[1]),
                "ca_file": str(tmp_path / "ca.pem"),
                "ca_sha256": hashlib.sha256((tmp_path / "ca.pem").read_bytes()).hexdigest(),
                "server_cert_sha256": pin(tmp_path / "server.pem"),
                "client_cert": str(tmp_path / "client.pem"), "client_key": str(tmp_path / "client.key")}
        assert peer.JournalPeerClient(**args).read() == witness.read()
        with pytest.raises(M1WitnessError):
            peer.JournalPeerClient(**{**args, "server_cert_sha256": "0" * 64}).read()
        with pytest.raises(M1WitnessError):
            peer.JournalPeerClient(**args)._request("POST", "/v1/local-checkpoint", {})
    finally:
        server.shutdown()
        server.server_close()
        witness.db.close()
