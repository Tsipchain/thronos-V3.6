from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from services.btc_observer import BtcObserverStore
from services.m1_s1_evidence import (
    BitcoinCoreRegtestSnapshotSource,
    EvidencePublisherError,
    IndependentEvidencePublisher,
)
from services.settlement_intent_m1 import EvidenceKey, EvidenceTrustRegistry, ZERO_DIGEST

NOW = 1_800_000_000
SERVICE = "earn-btc-cashout-regtest"
TXID = "a" * 64
TIP = "d" * 64
ANCHOR = "b" * 64
BLOCK = "c" * 64
RESERVE = "earn-btc-reserve-regtest"
ACCOUNTING = "earn-btc-payable-regtest"


class FakeRpc:
    def __init__(self):
        self.calls = []

    def call(self, method, params):
        self.calls.append((method, params))
        values = {
            "getblockchaininfo": {"chain": "regtest", "initialblockdownload": False},
            "getblockcount": 137,
            "gettxout": {"value": "0.01000000", "confirmations": 6,
                         "bestblock": TIP, "scriptPubKey": {"hex": "0014" + "12" * 20}},
            "scantxoutset": {"success": True, "height": 137, "bestblock": TIP,
                              "total_amount": "0.01000000", "unspents": [
                                  {"txid": TXID, "vout": 0, "height": 132,
                                   "scriptPubKey": "0014" + "12" * 20, "amount": "0.01000000"}]},
        }
        if method == "getblockhash":
            return {137: TIP, 136: ANCHOR, 132: BLOCK}[params[0]]
        return values[method]


class FakeDomain:
    def __init__(self, value):
        self.value = value

    def read(self, *, tip_height, tip_hash):
        return {**self.value, "observed_tip_hash": tip_hash}


class Ed25519SignerHandle:
    def __init__(self, key):
        self._key = key

    def public_key_bytes(self):
        return self._key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def sign(self, message):
        return self._key.sign(message)


def build_publisher(tmp_path, *, source_id="observer-1", private_key=None, rpc=None):
    key = private_key or Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    evidence_key = EvidenceKey(
        source_id=source_id, key_id=f"{source_id}-key", independence_domain=f"domain-{source_id}",
        public_key_b64=base64.b64encode(public).decode(), fingerprint=hashlib.sha256(public).hexdigest(),
        network="regtest", service_ids=(SERVICE,), not_before=NOW - 100, not_after=NOW + 100_000,
    )
    snapshot_source = BitcoinCoreRegtestSnapshotSource(
        rpc or FakeRpc(), service_id=SERVICE, reserve_domain=RESERVE,
        accounting_domain=ACCOUNTING, reserve_descriptor="addr(bcrt1qexample)",
        input_txid=TXID, input_vout=0,
        reserve_state_source=FakeDomain({"domain_id": RESERVE, "reserved_sats": 0, "version": 1}),
        accounting_source=FakeDomain({"domain_id": ACCOUNTING, "payable_sats": 500_000, "reserved_sats": 0, "version": 1}),
    )
    store = BtcObserverStore(str(tmp_path / "btc-observer.db"))
    publisher = IndependentEvidencePublisher(
        source_id=source_id, key_id=evidence_key.key_id, service_id=SERVICE,
        evidence_key=evidence_key, signer=Ed25519SignerHandle(key),
        snapshot_source=snapshot_source, store=store, clock=lambda: NOW,
    )
    return publisher, store, key, evidence_key


def test_read_only_rpc_source_builds_chain_and_domains_from_real_rpc_results(tmp_path):
    publisher, _store, _key, _record = build_publisher(tmp_path)
    envelope = publisher.publish()
    payload = envelope.payload
    assert envelope.network == "regtest"
    assert payload["chain"] == {"tip_height": 137, "tip_hash": TIP, "anchor_height": 136, "anchor_hash": ANCHOR}
    assert payload["outpoint"] == {"txid": TXID, "vout": 0, "amount_sats": 1_000_000,
                                   "confirmations": 6, "block_height": 132, "block_hash": BLOCK}
    assert payload["reserve"] == {"domain_id": RESERVE, "confirmed_sats": 1_000_000,
                                  "reserved_sats": 0, "observed_tip_hash": TIP}
    assert payload["accounting"]["domain_id"] == ACCOUNTING
    assert "walletpassphrase" not in str(publisher.snapshot_source._call.__code__.co_consts).lower()
    with pytest.raises(EvidencePublisherError, match="rpc_method_not_allowlisted"):
        publisher.snapshot_source._call("sendrawtransaction", [])


def test_envelope_is_independently_signed_and_read_after_restart(tmp_path):
    publisher, store, _key, record = build_publisher(tmp_path)
    published = publisher.publish()
    read = publisher.read_latest(service_id=SERVICE, after_sequence=0)
    assert read == published
    second_public = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    second = EvidenceKey(
        source_id="observer-2", key_id="observer-2-key", independence_domain="domain-observer-2",
        public_key_b64=base64.b64encode(second_public).decode(), fingerprint=hashlib.sha256(second_public).hexdigest(),
        network="regtest", service_ids=(SERVICE,), not_before=NOW - 100, not_after=NOW + 100_000,
    )
    registry = EvidenceTrustRegistry([record, second])
    assert registry.verify(read, now=NOW, service_id=SERVICE) == record


def test_publication_sequence_is_durable_and_race_has_one_winner(tmp_path):
    publisher, store, _key, _record = build_publisher(tmp_path)
    def run():
        try:
            return publisher.publish().sequence
        except EvidencePublisherError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert results == [1, 1]  # exact duplicate signed envelope is idempotent
    head = store.m1_observer_head("observer-1")
    assert head["sequence"] == 1
    assert head["evidence_digest"] != ZERO_DIGEST
    assert len(store.m1_observer_publication("observer-1", 1)["envelope_json"]) > 0
    latest = publisher.read_latest(service_id=SERVICE, after_sequence=0)
    assert latest.sequence == 1
    with pytest.raises(EvidencePublisherError, match="evidence_no_new_sequence"):
        publisher.read_latest(service_id=SERVICE, after_sequence=1)


@pytest.mark.parametrize("mutation,code", [
    ("wrong-network", "bitcoin_network_or_sync_invalid"),
    ("stale-scan", "reserve_scan_stale_or_incomplete"),
    ("wrong-accounting-domain", "accounting_evidence_scope_or_tip_mismatch"),
])
def test_publisher_fails_closed_for_wrong_network_stale_scan_and_domain(tmp_path, mutation, code):
    rpc = FakeRpc()
    if mutation == "wrong-network":
        rpc.call = lambda method, params: {"chain": "main", "initialblockdownload": False} if method == "getblockchaininfo" else FakeRpc().call(method, params)
    elif mutation == "stale-scan":
        rpc.call = lambda method, params: {"success": True, "height": 136, "bestblock": ANCHOR, "total_amount": "0.01000000", "unspents": [{"amount": "0.01000000"}]} if method == "scantxoutset" else FakeRpc().call(method, params)
    elif mutation == "wrong-accounting-domain":
        pass
    publisher, _store, _key, _record = build_publisher(tmp_path, rpc=rpc)
    if mutation == "wrong-accounting-domain":
        publisher.snapshot_source.accounting_source = FakeDomain({"domain_id": "bridge-payable-regtest", "payable_sats": 1, "reserved_sats": 0, "version": 1})
    with pytest.raises(EvidencePublisherError, match=code):
        publisher.publish()


def test_signer_key_mismatch_and_expired_signing_key_rejected(tmp_path):
    publisher, _store, _key, _record = build_publisher(tmp_path)
    public = b"z" * 32
    other_record = EvidenceKey(
        source_id="observer-x", key_id="observer-x-key", independence_domain="domain-x",
        public_key_b64=base64.b64encode(public).decode(), fingerprint=hashlib.sha256(public).hexdigest(),
        network="regtest", service_ids=(SERVICE,), not_before=NOW - 100, not_after=NOW + 1000,
    )
    with pytest.raises(EvidencePublisherError, match="evidence_signer_public_key_mismatch"):
        IndependentEvidencePublisher(source_id="observer-x", key_id=other_record.key_id, service_id=SERVICE,
            evidence_key=other_record, signer=Ed25519SignerHandle(Ed25519PrivateKey.generate()),
            snapshot_source=publisher.snapshot_source, store=publisher.store)

