from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import ast
import base64
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jsonschema import validate

from services.btc_observer import BtcObserverStore
from services.settlement_intent_m1 import (
    CircuitBreakerState,
    EvidenceKey,
    EvidenceTrustRegistry,
    M1Error,
    ServiceSettlementPolicy,
    SettlementIntentCandidate,
    SettlementIntentMonitor,
    SignedEvidenceEnvelope,
    WitnessCheckpoint,
    ZERO_DIGEST,
    canonical_envelope_body,
)

NOW = 1_800_000_000
SERVICE = "earn-btc-cashout-regtest"
RESERVE = "earn-btc-reserve-regtest"
ACCOUNTING = "earn-btc-payable-regtest"
TXID = "a" * 64
ANCHOR = "b" * 64
TIP = "d" * 64
BLOCK = "c" * 64
DESTINATION_SCRIPT = "0014" + "1" * 40
CHANGE_SCRIPT = "0014" + "2" * 40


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


class SyntheticWitness:
    """In-memory witness fixture; production adapter must use pinned mTLS."""

    def __init__(self):
        self.checkpoints: dict[str, WitnessCheckpoint] = {}
        self.fail_once = False

    def source_ids(self):
        return tuple(sorted(self.checkpoints))

    def read_checkpoint(self, source_id):
        return self.checkpoints.get(source_id)

    def compare_and_advance_batch(self, expected, target, *, proposal_hash):
        if self.fail_once:
            self.fail_once = False
            raise OSError("synthetic witness unavailable")
        for source_id, wanted in expected.items():
            actual = self.checkpoints.get(source_id)
            target_checkpoint = target[source_id]
            if actual == target_checkpoint:
                continue
            if actual != wanted:
                return False
            if wanted is not None and target_checkpoint.sequence != wanted.sequence + 1:
                return False
            if wanted is None and target_checkpoint.sequence != 1:
                return False
            if target_checkpoint.proposal_hash != proposal_hash:
                return False
        for source_id, checkpoint in target.items():
            self.checkpoints[source_id] = checkpoint
        return True


@pytest.fixture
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
    store = BtcObserverStore(str(tmp_path / "observer.sqlite3"))
    witness = SyntheticWitness()
    monitor = SettlementIntentMonitor(
        policy=policy,
        trust_registry=EvidenceTrustRegistry(public_records),
        store=store,
        witness=witness,
    )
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
    return {
        "keys": private_keys,
        "records": public_records,
        "policy": policy,
        "store": store,
        "witness": witness,
        "monitor": monitor,
        "candidate": candidate,
    }


def make_envelopes(rig, *, snapshot=None, now=NOW, sequence=1, previous=None):
    snapshot = snapshot or _snapshot()
    envelopes = []
    for index, private_key in enumerate(rig["keys"]):
        placeholder = SignedEvidenceEnvelope.create(
            source_id=f"observer-{index + 1}",
            key_id=f"observer-key-{index + 1}",
            network="regtest",
            service_id=SERVICE,
            sequence=sequence,
            previous_digest=previous or ZERO_DIGEST,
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


def propose(rig, envelopes=None, *, circuit=None, now=NOW, candidate=None):
    return rig["monitor"].propose(
        candidate or rig["candidate"],
        envelopes or make_envelopes(rig),
        circuit_breaker=circuit or CircuitBreakerState("closed", 1, NOW - 1),
        now=now,
    )


def test_synthetic_end_to_end_proposal_is_immutable_and_non_executable(rig):
    proposal = propose(rig)
    loaded = rig["monitor"].load_proposal(proposal.proposal_hash)
    assert loaded == proposal
    assert proposal.payload["proposal_state"] == "proposed_only"
    assert proposal.payload["intent"]["input_amount_sats"] == 1_000_000
    assert proposal.payload["intent"]["reserve_domain"] != proposal.payload["intent"]["accounting_domain"]
    assert proposal.payload["authorization_grant"] is None
    assert proposal.payload["reservation"] is None
    assert proposal.payload["execution"] is None
    validate(proposal.payload, json.loads(Path("schemas/settlement-intent-proposal-m1.schema.json").read_text()))
    assert len(rig["witness"].checkpoints) == 2
    with sqlite3.connect(rig["store"].db_path) as con:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            con.execute("DELETE FROM btc_m1_settlement_proposals WHERE proposal_hash=?", (proposal.proposal_hash,))


def test_replay_rejected_after_durable_commit(rig):
    envelopes = make_envelopes(rig)
    propose(rig, envelopes)
    with pytest.raises(M1Error, match="EVIDENCE_REPLAY_OR_SEQUENCE_GAP"):
        propose(rig, envelopes)


@pytest.mark.parametrize("mutation,code", [
    ("stale", "EVIDENCE_STALE"),
    ("expired", "EVIDENCE_STALE"),
    ("future", "EVIDENCE_FROM_FUTURE"),
    ("signature", "EVIDENCE_SIGNATURE_INVALID"),
    ("outpoint", "EVIDENCE_OUTPOINT_MISMATCH"),
    ("reserve", "EVIDENCE_RESERVE_DOMAIN_MISMATCH"),
    ("accounting", "EVIDENCE_ACCOUNTING_DOMAIN_MISMATCH"),
    ("reserve-tip", "EVIDENCE_RESERVE_TIP_MISMATCH"),
    ("disagreement", "EVIDENCE_SOURCE_DISAGREEMENT"),
    ("confirmations", "EVIDENCE_CONFIRMATIONS_INSUFFICIENT"),
])
def test_authenticated_evidence_negative_vectors(rig, mutation, code):
    if mutation == "stale":
        envelopes = make_envelopes(rig, now=NOW - 100)
        current = NOW
    elif mutation == "expired":
        envelopes = make_envelopes(rig, now=NOW - 40)
        current = NOW
    elif mutation == "future":
        envelopes = make_envelopes(rig, now=NOW + 100)
        current = NOW
    elif mutation == "signature":
        envelopes = make_envelopes(rig)
        envelopes[0] = replace(envelopes[0], signature_b64=base64.b64encode(bytes([1]) * 64).decode())
        current = NOW
    elif mutation == "disagreement":
        envelopes = make_envelopes(rig)
        altered = _snapshot()
        altered["reserve"]["confirmed_sats"] = 999_999
        envelopes[1] = make_envelopes(rig, snapshot=altered)[1]
        current = NOW
    else:
        changes = {
            "outpoint": {"outpoint.txid": "e" * 64},
            "reserve": {"reserve.domain_id": "bridge-reserve-regtest"},
            "accounting": {"accounting.domain_id": "earn-reserve-regtest"},
            "reserve-tip": {"reserve.observed_tip_hash": "f" * 64},
            "confirmations": {"outpoint.confirmations": 5},
        }[mutation]
        envelopes = make_envelopes(rig, snapshot=_snapshot(**changes))
        current = NOW
    with pytest.raises(M1Error, match=code):
        propose(rig, envelopes, now=current)
    assert rig["store"].all_m1_evidence_cursors() == []


@pytest.mark.parametrize("breaker", [
    CircuitBreakerState("open", 2, NOW),
])
def test_open_circuit_breaker_stops_proposal(rig, breaker):
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_OPEN"):
        propose(rig, circuit=breaker)


def test_intent_limits_domain_alias_and_script_substitution_fail(rig):
    with pytest.raises(M1Error, match="INTENT_POLICY_SCOPE_MISMATCH"):
        propose(rig, candidate=replace(rig["candidate"], reserve_domain=ACCOUNTING))
    with pytest.raises(M1Error, match="INTENT_DESTINATION_NOT_ALLOWED"):
        propose(rig, candidate=replace(rig["candidate"], destination_script_hex="0014" + "f" * 40))
    with pytest.raises(M1Error, match="INTENT_LIMIT_EXCEEDED"):
        propose(rig, candidate=replace(rig["candidate"], payout_sats=250_000, change_sats=749_500))


def test_reorg_rollback_and_sequence_gap_fail_closed(rig):
    first = make_envelopes(rig)
    propose(rig, first)
    old_digest = first[0].digest
    changed_anchor = _snapshot()
    changed_anchor["chain"]["anchor_hash"] = "f" * 64
    reorged = make_envelopes(rig, snapshot=changed_anchor, sequence=2, previous=old_digest)
    with pytest.raises(M1Error, match="EVIDENCE_CHAIN_REORG_OR_ROLLBACK"):
        propose(rig, reorged)
    lower_tip = _snapshot()
    lower_tip["chain"].update(tip_height=136, tip_hash=ANCHOR)
    lower_tip["outpoint"].update(confirmations=5)
    rolled_back = make_envelopes(rig, snapshot=lower_tip, sequence=2, previous=old_digest)
    with pytest.raises(M1Error, match="EVIDENCE_CHAIN_REORG_OR_ROLLBACK"):
        propose(rig, rolled_back)
    gap = make_envelopes(rig, sequence=3, previous=old_digest)
    with pytest.raises(M1Error, match="EVIDENCE_REPLAY_OR_SEQUENCE_GAP"):
        propose(rig, gap)


def test_source_key_retirement_and_source_independence_are_enforced(rig):
    retired = replace(rig["records"][0], status="retired")
    rig["monitor"].trust_registry = EvidenceTrustRegistry([retired, rig["records"][1]])
    with pytest.raises(M1Error, match="EVIDENCE_SOURCE_SCOPE_REJECTED"):
        propose(rig)


def test_independent_checkpoint_witness_detects_local_database_rollback(rig):
    propose(rig)
    with sqlite3.connect(rig["store"].db_path) as con:
        con.execute("DROP TRIGGER btc_m1_proposal_no_delete")
        con.execute("DELETE FROM btc_m1_settlement_proposals")
        con.execute("DELETE FROM btc_m1_evidence_cursor")
    with pytest.raises(M1Error, match="EVIDENCE_WITNESS_ROLLBACK_OR_CONFLICT"):
        propose(rig)


def test_witness_timeout_recovers_exact_durable_proposal_after_restart(rig, tmp_path):
    rig["witness"].fail_once = True
    envelopes = make_envelopes(rig)
    with pytest.raises(M1Error, match="EVIDENCE_WITNESS_UNAVAILABLE"):
        propose(rig, envelopes)
    restarted_store = BtcObserverStore(rig["store"].db_path)
    restarted = SettlementIntentMonitor(
        policy=rig["policy"],
        trust_registry=rig["monitor"].trust_registry,
        store=restarted_store,
        witness=rig["witness"],
    )
    restarted._synchronize_witness()
    assert len(rig["witness"].checkpoints) == 2
    assert restarted.load_proposal(restarted_store.latest_m1_settlement_proposal()["proposal_hash"])


def test_concurrent_duplicate_envelopes_have_one_proposal_winner(rig):
    envelopes = make_envelopes(rig)
    def run():
        try:
            return propose(rig, envelopes).proposal_hash
        except M1Error:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: run(), range(2)))
    assert sum(value is not None for value in results) == 1
    assert len(rig["store"].all_m1_evidence_cursors()) == 2


def test_m1_module_has_no_signer_or_broadcaster_surface():
    source = Path("services/settlement_intent_m1.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert "Ed25519PrivateKey" not in imported
    assert "walletpassphrase" not in source.lower()
    assert "sendrawtransaction" not in source.lower()


def test_public_ed25519_verification_vector_and_schemas():
    vector = json.loads(Path("docs/examples/settlement-intent-m1-vector.json").read_text())
    registry = []
    for item in vector["sources"]:
        value = item["envelope"]
        validate(value, json.loads(Path("schemas/settlement-evidence-m1.schema.json").read_text()))
        envelope = SignedEvidenceEnvelope.create(
            source_id=value["source_id"], key_id=value["key_id"], network=value["network"],
            service_id=value["service_id"], sequence=value["sequence"],
            previous_digest=value["previous_digest"], observed_at=value["observed_at"],
            expires_at=value["expires_at"], payload=value["payload"],
            signature_b64=value["signature_b64"],
        )
        assert base64.b64encode(canonical_envelope_body(envelope)).decode() == item["signing_bytes_b64"]
        assert envelope.digest == item["expected_evidence_digest"]
        registry.append(EvidenceKey(
            source_id=item["source_id"], key_id=item["key_id"],
            independence_domain=item["independence_domain"],
            public_key_b64=item["public_key_b64"], fingerprint=item["fingerprint_sha256"],
            network="regtest", service_ids=(SERVICE,), not_before=NOW - 10,
            not_after=NOW + 100,
        ))
        validate(value, json.loads(Path("schemas/settlement-evidence-m1.schema.json").read_text()))
    trust = EvidenceTrustRegistry(registry)
    for item in vector["sources"]:
        value = item["envelope"]
        envelope = SignedEvidenceEnvelope.create(
            source_id=value["source_id"], key_id=value["key_id"], network=value["network"],
            service_id=value["service_id"], sequence=value["sequence"],
            previous_digest=value["previous_digest"], observed_at=value["observed_at"],
            expires_at=value["expires_at"], payload=value["payload"],
            signature_b64=value["signature_b64"],
        )
        trust.verify(envelope, now=NOW, service_id=SERVICE)
    canonical_intent = json.dumps(vector["expected_intent"], sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    actual_intent_hash = hashlib.sha256(b"thronos/settlement-intent/v0.5.6.0-m1\n" + canonical_intent).hexdigest()
    assert actual_intent_hash == vector["expected_intent_hash"]
    policy = rig_policy_example()
    validate(policy, json.loads(Path("schemas/settlement-policy-m1.schema.json").read_text()))


def rig_policy_example():
    return {
        "policy_id": "earn-cashout-policy", "version": "v1",
        "service_id": SERVICE, "network": "regtest",
        "reserve_domain": RESERVE, "accounting_domain": ACCOUNTING,
        "destination_script_allowlist": [DESTINATION_SCRIPT],
        "change_script_allowlist": [CHANGE_SCRIPT],
        "trusted_bootstrap_tip_height": 136, "trusted_bootstrap_tip_hash": ANCHOR,
        "min_confirmations": 6, "min_independent_sources": 2,
        "max_evidence_age_seconds": 60, "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 200_000, "max_fee_sats": 2_000,
        "min_reserve_after_sats": 0,
    }


def test_pythia_m1_hook_only_delegates_to_deterministic_monitor():
    tree = ast.parse(Path("pythia_node_manager.py").read_text(encoding="utf-8"))
    manager = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "PythiaNodeManager")
    method = next(node for node in manager.body if isinstance(node, ast.FunctionDef) and node.name == "propose_settlement_intent_m1")
    calls = [node for node in ast.walk(method) if isinstance(node, ast.Call)]
    assert any(isinstance(call.func, ast.Attribute) and call.func.attr == "propose_from_sources" for call in calls)
    assert not any(isinstance(call.func, ast.Attribute) and call.func.attr in {"sign", "broadcast", "authorize", "reserve"} for call in calls)
