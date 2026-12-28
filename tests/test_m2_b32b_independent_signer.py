"""Real local TLS 1.3 and SQLite acceptance; synthetic Bitcoin evidence only."""
from dataclasses import asdict, replace
import base64
import copy
from contextlib import closing
import hashlib
import ipaddress
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from services.btc_observer import BtcObserverStore
from services.settlement_intent_m1 import (
    CircuitBreakerState, EvidenceKey, EvidenceTrustRegistry, M1Error, ServiceSettlementPolicy,
    SettlementIntentCandidate, SignedEvidenceEnvelope, TRUST_REGISTRY_DOMAIN, GovernanceKey,
    ZERO_DIGEST, _canonical, _sha256, load_local_pinned_settlement_policy,
)
from services.m1_s1_witness import M1WitnessError
from services.m1_verified_coordinator import M1V3WitnessClient, VerifiedSettlementCoordinator
from services.m2_authorization_binding import M2AuthorizationBinding
from services.m2_independent_signer_gate import M2WitnessAdmissionClient, verify_signer_handoff
from thronos_regtest_settlement.witness import build_witness_server
from thronos_regtest_settlement.protocol import approve_intent, issue_grant, txid_from_raw, encode_varint
from thronos_regtest_settlement.security import ContractError, b64u, digest_bytes, iso, public_key_bytes, utc_now
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.bootstrap import FRESH_AUTHORITY_ID

NOW = int(time.time())
SERVICE = "earn-btc-cashout-regtest"
RESERVE = "earn-btc-reserve-regtest"
ACCOUNTING = "earn-btc-payable-regtest"
TXID = "a" * 64
ANCHOR = "b" * 64
TIP = "d" * 64
BLOCK = "c" * 64
DESTINATION_SCRIPT = "0014" + "1" * 40
CHANGE_SCRIPT = "0014" + "2" * 40


def make_governance_records(private_keys):
    records = []
    for index, key in enumerate(private_keys):
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        records.append(GovernanceKey(
            key_id=f"governance-key-{index + 1}",
            independence_domain=f"governance-domain-{index + 1}",
            public_key_b64=base64.b64encode(public).decode("ascii"),
            fingerprint=hashlib.sha256(public).hexdigest(),
        ))
    return records


def make_registry_manifest(keys, root_key, *, governance_keys=None, revision=1, previous=ZERO_DIGEST):
    governance_keys = governance_keys or make_governance_records(
        [Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()])
    body = {
        "schema": "thronos/m1-evidence-key-registry/v1",
        "revision": revision,
        "not_before": NOW - 10_000,
        "expires_at": NOW + 100_000,
        "previous_digest": previous,
        "keys": [{
            "source_id": key.source_id, "key_id": key.key_id,
            "independence_domain": key.independence_domain,
            "public_key_b64": key.public_key_b64, "fingerprint": key.fingerprint,
            "network": key.network, "service_ids": list(key.service_ids),
            "not_before": key.not_before, "not_after": key.not_after,
            "status": key.status,
        } for key in keys],
        "governance_keys": [{
            "key_id": key.key_id,
            "independence_domain": key.independence_domain,
            "public_key_b64": key.public_key_b64,
            "fingerprint": key.fingerprint,
            "status": key.status,
        } for key in governance_keys],
    }
    signing_bytes = TRUST_REGISTRY_DOMAIN + json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    manifest = {**body, "signature_b64": base64.b64encode(root_key.sign(signing_bytes)).decode("ascii")}
    root_public = root_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    registry = EvidenceTrustRegistry.from_signed_manifest(
        manifest, root_public_key_b64=base64.b64encode(root_public).decode("ascii"),
        pinned_root_fingerprint=hashlib.sha256(root_public).hexdigest(), now=NOW,
        minimum_revision=revision, expected_previous_digest=previous if revision > 1 else None,
    )
    return manifest, registry


def _snapshot(**overrides):
    result = {
        "service_id": SERVICE,
        "network": "regtest",
        "chain": {
            "tip_height": 137,
            "tip_hash": TIP,
            "anchor_height": 136,
            "anchor_hash": ANCHOR,
        },
        "outpoint": {
            "txid": TXID,
            "vout": 0,
            "amount_sats": 1_000_000,
            "confirmations": 6,
            "block_height": 132,
            "block_hash": BLOCK,
        },
        "reserve": {
            "domain_id": RESERVE,
            "confirmed_sats": 1_000_000,
            "reserved_sats": 0,
            "observed_tip_hash": TIP,
        },
        "accounting": {
            "domain_id": ACCOUNTING,
            "payable_sats": 500_000,
            "reserved_sats": 0,
            "version": 1,
            "observed_tip_hash": TIP,
        },
    }
    for path, value in overrides.items():
        section, field = path.split(".", 1)
        result[section][field] = value
    return result


def rig(tmp_path):
    private_keys = [Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()]
    public_records = []
    for index, key in enumerate(private_keys):
        public = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        source_id = f"observer-{index + 1}"
        public_records.append(EvidenceKey(
            source_id=source_id,
            key_id=f"observer-key-{index + 1}",
            independence_domain=f"operator-domain-{index + 1}",
            public_key_b64=base64.b64encode(public).decode("ascii"),
            fingerprint=__import__("hashlib").sha256(public).hexdigest(),
            network="regtest",
            service_ids=(SERVICE,),
            not_before=NOW - 10_000,
            not_after=NOW + 100_000,
        ))
    policy = ServiceSettlementPolicy(
        policy_id="earn-cashout-policy",
        version="v1",
        service_id=SERVICE,
        network="regtest",
        reserve_domain=RESERVE,
        accounting_domain=ACCOUNTING,
        destination_script_allowlist=(DESTINATION_SCRIPT,),
        change_script_allowlist=(CHANGE_SCRIPT,),
        trusted_bootstrap_tip_height=136,
        trusted_bootstrap_tip_hash=ANCHOR,
        min_confirmations=6,
        min_independent_sources=2,
        max_evidence_age_seconds=60,
        max_evidence_ttl_seconds=120,
        max_payout_sats=200_000,
        max_fee_sats=2_000,
        min_reserve_after_sats=0,
    )
    root_key = Ed25519PrivateKey.generate()
    governance_private = [Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()]
    governance_records = make_governance_records(governance_private)
    registry_manifest, trust_registry = make_registry_manifest(public_records, root_key, governance_keys=governance_records)
    candidate = SettlementIntentCandidate(
        service_id=SERVICE,
        network="regtest",
        reserve_domain=RESERVE,
        accounting_domain=ACCOUNTING,
        input_txid=TXID,
        input_vout=0,
        input_amount_sats=1_000_000,
        payout_sats=125_000,
        change_sats=874_500,
        fee_sats=500,
        max_fee_sats=1_000,
        destination_script_hex=DESTINATION_SCRIPT,
        change_script_hex=CHANGE_SCRIPT,
    )
    return dict(keys=private_keys, governance_private=governance_private, root_key=root_key,
                registry_manifest=registry_manifest, trust_registry=trust_registry,
                policy=policy, candidate=candidate)
def make_envelopes(rig, *, snapshot=None, now=NOW, sequence=1, previous=None, previous_by_source=None):
    snapshot = snapshot or _snapshot()
    envelopes = []
    for index, private_key in enumerate(rig["keys"]):
        placeholder = SignedEvidenceEnvelope.create(
            source_id=f"observer-{index + 1}",
            key_id=f"observer-key-{index + 1}",
            network="regtest",
            service_id=SERVICE,
            sequence=sequence,
            previous_digest=(previous_by_source or {}).get(f"observer-{index + 1}", previous or ZERO_DIGEST),
            observed_at=now,
            expires_at=now + 30,
            payload=snapshot,
            signature_b64=base64.b64encode(bytes(64)).decode("ascii"),
        )
        signature = private_key.sign(placeholder.signing_bytes())
        envelopes.append(replace(
            placeholder,
            signature_b64=base64.b64encode(signature).decode("ascii"),
        ))
    return envelopes


def make_breaker(rig, *, state="closed", version=1, changed_at=NOW - 1,
                 expires_at=NOW + 90, previous=ZERO_DIGEST):
    unsigned = CircuitBreakerState(state, version, changed_at, expires_at, previous, "synthetic-test", ())
    signers = rig["governance_private"] if state == "closed" else rig["governance_private"][:1]
    signatures = tuple({
        "key_id": f"governance-key-{index + 1}",
        "signature_b64": base64.b64encode(key.sign(unsigned.signing_bytes())).decode("ascii"),
    } for index, key in enumerate(signers))
    return replace(unsigned, signatures=signatures)



def provision_tls(folder):
    now = utc_now()
    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = name("M2 test CA")
    def builder(subject, public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                .public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1)))
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (builder(ca_name, ca_key.public_key())
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(ca_ski, critical=False)
          .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
          .sign(ca_key, hashes.SHA256()))
    ca_file = folder / "ca.pem"
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    result = {"ca_file": str(ca_file), "ca_sha256": _sha256(ca_file.read_bytes())}
    for label, cn in (("server", "localhost"), ("m1", "thronos-m1-evidence-monitor"),
                      ("m2", "thronos-m2-admission-reader")):
        key = ec.generate_private_key(ec.SECP256R1())
        b = builder(name(cn), key.public_key()).add_extension(
            x509.BasicConstraints(ca=False, path_length=None), critical=True)
        b = (b.add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
             .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True))
        b = b.add_extension(x509.ExtendedKeyUsage([
            ExtendedKeyUsageOID.SERVER_AUTH if label == "server" else ExtendedKeyUsageOID.CLIENT_AUTH
        ]), critical=False)
        if label == "server":
            b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        cert = b.sign(ca_key, hashes.SHA256())
        cp, kp = folder / (label+".pem"), folder / (label+".key")
        cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
        kp.chmod(0o600)
        result[label] = (str(cp), str(kp), cert.fingerprint(hashes.SHA256()).hex())
    return result


def make_signer_case():
    now = utc_now()
    keys = {r: Ed25519PrivateKey.generate() for r in ("operator", "authority", "receipt")}
    records = {r: {"role": r, "key_id": "test-"+r, "identity": "test-"+r,
                   "public_key": b64u(public_key_bytes(k.public_key())), "status": "active",
                   "not_before": iso(now-timedelta(days=1)), "not_after": iso(now+timedelta(days=1))}
               for r,k in keys.items()}
    registry = {"profile": "thronos-regtest-public-key-registry-v0.5.5.0", "network": "regtest",
                "keys": list(records.values())}
    def txout(value, script):
        s = bytes.fromhex(script)
        return value.to_bytes(8,"little")+encode_varint(len(s))+s
    tx = (b"\x02\x00\x00\x00\x01"+bytes.fromhex(TXID)[::-1]+b"\0"*5
          + b"\xfd\xff\xff\xff\x02"+txout(125000, DESTINATION_SCRIPT)
          + txout(874500, CHANGE_SCRIPT)+b"\0"*4)
    psbt = b"psbt\xff\x01\x00"+encode_varint(len(tx))+tx+b"\0"*4
    intent = {
        "authorization_ref": "m2:unsigned-review", "cashout_id": "test-only",
        "network": "regtest", "tip_height": 137, "tip_hash": TIP,
        "input_outpoint": {"txid": TXID, "vout": 0}, "input_amount_sat": 1_000_000,
        "input_confirmations": 6, "destination_address": "test-destination",
        "destination_script_hex": DESTINATION_SCRIPT, "payout_sat": 125_000,
        "change_address": "test-change", "change_script_hex": CHANGE_SCRIPT,
        "change_amount_sat": 874_500, "fee_sat": 500, "max_fee_sat": 1_000,
        "fee_policy_id": "test", "prepared_psbt_sha256": digest_bytes(psbt),
        "unsigned_transaction_sha256": digest_bytes(tx), "unsigned_txid": txid_from_raw(tx),
        "reserve_domain": RESERVE, "reserve_sat": 1_000_000,
        "protected_earn_reserve_sat": 999_599_154, "protected_earn_delta_sat": 0,
        "signer_identity": "test-receipt", "signer_key_id": "test-receipt",
        "operator_identity": "test-operator", "operator_key_id": "test-operator",
        "authority_key_id": "test-authority", "receipt_key_id": "test-receipt",
        "lease_id": "test-lease", "lease_expires_at": iso(now+timedelta(minutes=10)),
        "fence_token": 1, "single_executor_id": "test-executor",
    }
    return registry, keys, records, intent, psbt


class IndependentSignerTest(unittest.TestCase):
    def test_real_mtls_current_admission(self):
        global NOW
        NOW = int(time.time())
        with tempfile.TemporaryDirectory(prefix="m2-b32b-") as work:
            folder = Path(work)
            data = rig(folder)
            policy_doc = _canonical(asdict(data["policy"]))
            pin = _sha256(b"thronos/m1/settlement-policy/v1\n" + policy_doc)
            policy = folder/"policy.json"
            policy.write_bytes(policy_doc); policy.chmod(0o600)
            provider = load_local_pinned_settlement_policy(policy, independently_pinned_fingerprint=pin)
            root_pub = data["root_key"].public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
            root_b64 = base64.b64encode(root_pub).decode("ascii"); root_pin = _sha256(root_pub)
            tls = provision_tls(folder)
            db = folder/"witness.sqlite3"
            server = build_witness_server(str(db),"127.0.0.1",0,*tls["server"][:2],tls["ca_file"],
                 expected_m1_client_sha256=tls["m1"][2], expected_m2_client_sha256=tls["m2"][2],
                 m1_root_public_key_b64=root_b64,m1_root_fingerprint=root_pin,
                 m1_policy_path=str(policy),m1_policy_fingerprint=pin)
            thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            try:
                common = dict(base_url="https://127.0.0.1:"+str(server.server_port),ca_file=tls["ca_file"],
                              ca_sha256=tls["ca_sha256"],server_cert_sha256=tls["server"][2])
                def client_args(role): return {"client_cert":tls[role][0],"client_key":tls[role][1]}
                writer = M1V3WitnessClient(**common,**client_args("m1"),policy_identity=provider.policy_identity())
                reader = M2WitnessAdmissionClient(**common,**client_args("m2"))
                def snapshot():
                    with closing(sqlite3.connect(str(db))) as con:
                        return list(con.iterdump())
                before = snapshot()
                with self.assertRaises(M1Error):
                    reader.read_current(proposal_hash="a"*64,request_digest="b"*64)
                self.assertEqual(before,snapshot())
                coordinator = VerifiedSettlementCoordinator(provider=provider,trust_registry=data["trust_registry"],
                    store=BtcObserverStore(str(folder/"coordinator.sqlite3")),witness=writer)
                breaker = make_breaker(data)
                prop = coordinator.propose(data["candidate"],make_envelopes(data),circuit_breaker=breaker,now=NOW)
                bind = M2AuthorizationBinding(coordinator=coordinator)
                registry,keys,records,intent,psbt = make_signer_case()
                prepared = bind.prepare_context(proposal_hash=prop.proposal_hash,candidate_intent=intent,
                    psbt_bytes=psbt,registry=registry,expected_executor_id="test-executor",expected_fence=1)
                intent = prepared["candidate_intent"]
                now = utc_now()
                scope = dict(authority_domain_id=FRESH_AUTHORITY_ID,registry_sha256=registry_sha256(registry))
                approval=approve_intent(intent,keys["operator"],records["operator"],now=now,
                    expires_at=now+timedelta(minutes=3),**scope)
                grant=issue_grant(intent,approval,keys["authority"],records["authority"],now=now,grant_seconds=120,**scope)["grant"]
                bundle = dict(profile="thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh",
                    schema_version=1,network="regtest",intent=intent,operator_approval=approval,grant=grant)
                handoff = bind.export_signer_handoff(prop.proposal_hash)
                args = dict(handoff=handoff,bundle=bundle,psbt_bytes=psbt,provider=provider,signer_registry=registry,
                    root_public_key_b64=root_b64,root_fingerprint=root_pin,witness=reader,
                    expected_executor_id="test-executor",expected_fence=1)
                before = snapshot()
                result = verify_signer_handoff(**args)
                self.assertEqual(result["context_hash"],prepared["context_hash"])
                self.assertFalse(result["signing_enabled"]); self.assertFalse(result["broadcast_enabled"])
                self.assertFalse(result["execution_enabled"]); self.assertIsNone(result["reservation"])
                print("REAL TLS 1.3 M2 INDEPENDENT SIGNER ADMISSION: PASS",flush=True)
                bad = copy.deepcopy(handoff); bad["receipt"]["committed_at"] += 1
                for changes in ({"handoff":bad},{"psbt_bytes":psbt+b"x"},{"root_public_key_b64": "A"*44},
                                {"expected_fence":2}):
                    with self.assertRaises((M1Error,ContractError)):
                        verify_signer_handoff(**{**args,**changes})
                wrong_reader=M2WitnessAdmissionClient(**common,**client_args("m1"))
                with self.assertRaises(M1Error):
                    verify_signer_handoff(**{**args,"witness":wrong_reader})
                wrong_writer=M1V3WitnessClient(**common,**client_args("m2"),policy_identity=provider.policy_identity())
                with self.assertRaises((M1Error, M1WitnessError)):
                    wrong_writer.read_all_checkpoints()
                with self.assertRaises((M1Error, M1WitnessError)):
                    wrong_writer.submit_commit_request(handoff["request"])
                self.assertEqual(before,snapshot())
                print("M2 ROLE SEPARATION, INVALID HANDOFFS AND NO WITNESS MUTATION: PASS",flush=True)
                opening = make_breaker(data, state="open", version=2, changed_at=int(time.time()),
                    expires_at=int(time.time())+90, previous=breaker.digest)
                self.assertTrue(writer.compare_and_set_m1_signed_circuit_breaker(
                    writer.read_m1_circuit_breaker(), {"version":2,"digest":opening.digest,"payload":opening.as_record()},
                    signed_manifest=data["registry_manifest"]))
                before = snapshot()
                with self.assertRaises(M1Error):
                    verify_signer_handoff(**args)
                self.assertEqual(before,snapshot())
                print("SIGNED GOVERNANCE OPEN BREAKER BLOCKS CURRENT ADMISSION: PASS",flush=True)
            finally:
                server.shutdown(); thread.join(timeout=10); server.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
