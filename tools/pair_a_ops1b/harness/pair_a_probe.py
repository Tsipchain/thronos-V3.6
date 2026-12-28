"""Disposable two-host M2 admission acceptance. Never opens an operational database."""
from __future__ import annotations
import argparse, base64, hashlib, json, os, sqlite3, sys, tempfile, threading, time, zipfile
from contextlib import ExitStack, closing
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from urllib.request import Request
from urllib.error import HTTPError
from datetime import timedelta

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
import test_m2_b32b_independent_signer as f
import services.m2_private_admission_transport as transport
from services.m2_independent_signer_gate import M2WitnessAdmissionClient, verify_signer_handoff
from services.settlement_intent_m1 import M1Error
from thronos_regtest_settlement.security import strict_json

def need(ok,message):
    if not ok: raise RuntimeError(message)

def sha(raw): return hashlib.sha256(raw).hexdigest()

def dump(db):
    with closing(sqlite3.connect(str(db))) as con:
        return list(con.iterdump())

def provision_tls(folder,ip):
    # Same fixture roles, with an IP SAN for the actual private interface.
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    import ipaddress
    from thronos_regtest_settlement.security import utc_now
    now=utc_now()
    def name(cn): return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)])
    ca_key=ec.generate_private_key(ec.SECP256R1()); cn=name("DISPOSABLE M2 Pair A test CA")
    def builder(subject,public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(cn).public_key(public)
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(hours=1))
          .not_valid_after(now+timedelta(hours=2)))
    ca_ski=x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca=(builder(cn,ca_key.public_key())
        .add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
        .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,key_encipherment=False,data_encipherment=False,key_agreement=False,key_cert_sign=True,crl_sign=True,encipher_only=False,decipher_only=False),True)
        .add_extension(ca_ski,False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski),False)
        .sign(ca_key,hashes.SHA256()))
    ca_file=folder/"ca.pem"; ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    result={"ca_file":str(ca_file),"ca_sha256":sha(ca_file.read_bytes())}
    for label,role in (("server","m2-pair-a-test-server"),("m1","thronos-m1-evidence-monitor"),("m2","thronos-m2-admission-reader"),("control","m2-b37-disposable-control"),("execution","thronos-regtest-signer")):
        key=ec.generate_private_key(ec.SECP256R1())
        b=builder(name(role),key.public_key()).add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
        b=(b.add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),False)
           .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski),False)
           .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,key_encipherment=False,data_encipherment=False,key_agreement=False,key_cert_sign=False,crl_sign=False,encipher_only=False,decipher_only=False),True))
        b=b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if label=="server" else ExtendedKeyUsageOID.CLIENT_AUTH]),False)
        if label=="server":
            b=b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(a)) for a in sorted({"127.0.0.1",ip})]),False)
        cert=b.sign(ca_key,hashes.SHA256()); cp=folder/(label+".pem"); kp=folder/(label+".key")
        cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        kp.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        kp.chmod(0o600); result[label]=(str(cp),str(kp),cert.fingerprint(hashes.SHA256()).hex())
    return result

def start(stack,server):
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
    def stop():
        server.shutdown(); t.join(10); server.server_close()
    stack.callback(stop)
    return server

