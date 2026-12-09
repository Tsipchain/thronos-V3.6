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
    TRUST_REGISTRY_DOMAIN,
    GovernanceKey,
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


class SyntheticWitness:
    """In-memory witness fixture; production adapter must use pinned mTLS."""

    def __init__(self):
        self.checkpoints: dict[str, WitnessCheckpoint] = {}
        self.registry_state = None
        self.breaker_state = None
        self.fail_once = False
        self.fail_control_once = False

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

    def read_m1_registry_state(self):
        return self.registry_state

    def compare_and_set_m1_registry(self, expected, target):
        if self.fail_control_once:
            self.fail_control_once = False
            return False
        if self.registry_state == target:
            return True
        if self.registry_state != expected:
            return False
        if expected is not None and (target["revision"] != expected["revision"] + 1
                                     or target["root_fingerprint"] != expected["root_fingerprint"]):
            return False
        if expected is None and target["revision"] != 1:
            return False
        self.registry_state = dict(target)
        return True

    def read_m1_circuit_breaker(self):
        return self.breaker_state

    def compare_and_set_m1_circuit_breaker(self, expected, target):
        if self.fail_control_once:
            self.fail_control_once = False
            return False
        if self.breaker_state == target:
            return True
        if self.breaker_state != expected:
            return False
        if expected is not None and target["version"] != expected["version"] + 1:
            return False
        if expected is None and target["version"] != 1:
            return False
        self.breaker_state = dict(target)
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
    root_key = Ed25519PrivateKey.generate()
    governance_private = [Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()]
    governance_records = make_governance_records(governance_private)
    registry_manifest, trust_registry = make_registry_manifest(public_records, root_key, governance_keys=governance_records)
    store = BtcObserverStore(str(tmp_path / "observer.sqlite3"))
    witness = SyntheticWitness()
    monitor = SettlementIntentMonitor(
        policy=policy,
        trust_registry=trust_registry,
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
        "root_key": root_key,
        "governance_private": governance_private,
        "governance_records": governance_records,
        "registry_manifest": registry_manifest,
        "policy": policy,
        "store": store,
        "witness": witness,
        "monitor": monitor,
        "candidate": candidate,
    }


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


def propose(rig, envelopes=None, *, circuit=None, now=NOW, candidate=None):
    return rig["monitor"].propose(
        candidate or rig["candidate"],
        envelopes or make_envelopes(rig),
        circuit_breaker=circuit or make_breaker(rig),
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
    "open",
])
def test_open_circuit_breaker_stops_proposal(rig, breaker):
    breaker = make_breaker(rig, state=breaker)
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_OPEN"):
        propose(rig, circuit=breaker)


def test_circuit_breaker_requires_independent_signatures_and_rejects_replay(rig):
    unsigned = CircuitBreakerState("closed", 1, NOW - 1, NOW + 90, ZERO_DIGEST, "synthetic-test", ())
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_APPROVALS_INSUFFICIENT"):
        propose(rig, circuit=unsigned)
    valid = make_breaker(rig)
    bad_signature = replace(valid, signatures=(
        {"key_id": "governance-key-1", "signature_b64": base64.b64encode(b"\0" * 64).decode()},
        valid.signatures[1],
    ))
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_SIGNATURE_INVALID"):
        propose(rig, circuit=bad_signature)
    propose(rig, circuit=valid)
    conflicting = make_breaker(rig, version=1, changed_at=NOW)
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_ROLLBACK_OR_CONFLICT"):
        propose(rig, circuit=conflicting)


def test_circuit_breaker_revoked_governance_key_is_rejected(rig):
    propose(rig)
    registry = rig["monitor"].trust_registry
    governance = [replace(item, status="revoked") for item in rig["governance_records"]]
    _, updated = make_registry_manifest(rig["records"], rig["root_key"], governance_keys=governance,
                                        revision=2, previous=registry.manifest_digest)
    rig["monitor"].trust_registry = updated
    with pytest.raises(M1Error, match="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING"):
        propose(rig)


def test_authenticated_control_high_water_survives_monitor_restart(rig):
    first_envelopes = make_envelopes(rig)
    first = propose(rig, first_envelopes)
    restarted = SettlementIntentMonitor(
        policy=rig["policy"], trust_registry=rig["monitor"].trust_registry,
        store=rig["store"], witness=rig["witness"],
    )
    next_snapshot = _snapshot()
    next_snapshot["chain"] = {"tip_height": 138, "tip_hash": "e" * 64,
                              "anchor_height": 137, "anchor_hash": TIP}
    next_snapshot["outpoint"]["confirmations"] = 7
    next_snapshot["reserve"]["observed_tip_hash"] = "e" * 64
    next_snapshot["accounting"]["observed_tip_hash"] = "e" * 64
    next_envelopes = make_envelopes(
        rig, snapshot=next_snapshot, sequence=2,
        previous_by_source={item.source_id: item.digest for item in first_envelopes},
    )
    proposal = restarted.propose(
        rig["candidate"], next_envelopes, circuit_breaker=make_breaker(rig), now=NOW,
    )
    assert proposal.proposal_hash != first.proposal_hash
    assert rig["witness"].registry_state["revision"] == 1
    assert rig["witness"].breaker_state["version"] == 1


def test_authenticated_control_detects_witness_rollback(rig):
    propose(rig)
    rig["witness"].registry_state = None
    with pytest.raises(M1Error, match="EVIDENCE_TRUST_REGISTRY_ROLLBACK_OR_CONFLICT"):
        propose(rig)


def test_pending_control_cas_recovers_only_exact_signed_state(rig):
    rig["witness"].fail_control_once = True
    envelopes = make_envelopes(rig)
    with pytest.raises(M1Error, match="EVIDENCE_TRUST_REGISTRY_ROLLBACK_OR_CONFLICT"):
        propose(rig, envelopes)
    local = rig["store"].m1_control_state("evidence_registry")
    assert local is not None and local["witness_acked"] is False
    proposal = propose(rig, envelopes)
    assert proposal.payload["proposal_state"] == "proposed_only"
    assert rig["store"].m1_control_state("evidence_registry")["witness_acked"] is True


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
    propose(rig)  # pin revision 1 at the independent witness before rotation
    retired = replace(rig["records"][0], status="retired")
    _, rig["monitor"].trust_registry = make_registry_manifest(
        [retired, rig["records"][1]], rig["root_key"], governance_keys=rig["governance_records"], revision=2,
        previous=rig["monitor"].trust_registry.manifest_digest,
    )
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


def test_signed_registry_pin_downgrade_substitution_and_revocation(rig):
    registry = rig["monitor"].trust_registry
    propose(rig)  # establish the independent registry and circuit-breaker high-water
    assert registry.authenticated
    assert registry.manifest_digest == hashlib.sha256(json.dumps(rig["registry_manifest"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    with pytest.raises(M1Error, match="EVIDENCE_TRUST_ROOT_PIN_MISMATCH"):
        EvidenceTrustRegistry.from_signed_manifest(
            rig["registry_manifest"], root_public_key_b64=base64.b64encode(b"x" * 32).decode(),
            pinned_root_fingerprint="0" * 64, now=NOW, minimum_revision=1,
        )
    with pytest.raises(M1Error, match="EVIDENCE_TRUST_MANIFEST_STALE_OR_DOWNGRADED"):
        EvidenceTrustRegistry.from_signed_manifest(
            rig["registry_manifest"],
            root_public_key_b64=base64.b64encode(rig["root_key"].public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode(),
            pinned_root_fingerprint=registry.root_fingerprint, now=NOW, minimum_revision=2,
        )
    changed = dict(rig["registry_manifest"])
    changed["keys"] = list(changed["keys"])
    changed["keys"][0] = dict(changed["keys"][0], status="revoked")
    with pytest.raises(M1Error, match="EVIDENCE_TRUST_MANIFEST_SIGNATURE_INVALID"):
        EvidenceTrustRegistry.from_signed_manifest(
            changed,
            root_public_key_b64=base64.b64encode(rig["root_key"].public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode(),
            pinned_root_fingerprint=registry.root_fingerprint, now=NOW, minimum_revision=1,
        )
    revoked = replace(rig["records"][0], status="revoked")
    _, revoked_registry = make_registry_manifest([revoked, rig["records"][1]], rig["root_key"], governance_keys=rig["governance_records"], revision=2, previous=registry.manifest_digest)
    rig["monitor"].trust_registry = revoked_registry
    with pytest.raises(M1Error, match="EVIDENCE_SOURCE_SCOPE_REJECTED"):
        propose(rig)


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


def test_pythia_oracle_cannot_self_attest_financial_evidence():
    tree = ast.parse(Path("pythia_node_manager.py").read_text(encoding="utf-8"))
    manager = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "PythiaNodeManager")
    method = next(node for node in manager.body if isinstance(node, ast.FunctionDef) and node.name == "oracle_verify_data")
    calls = [node for node in ast.walk(method) if isinstance(node, ast.Call)]
    assert not any(isinstance(call.func, ast.Attribute) and call.func.attr == "_sign_oracle_data" for call in calls)
    returned = [node for node in ast.walk(method) if isinstance(node, ast.Dict)]
    receipt = next(node for node in returned if any(isinstance(key, ast.Constant) and key.value == "financial_trust_eligible" for key in node.keys))
    fields = {key.value: value for key, value in zip(receipt.keys, receipt.values) if isinstance(key, ast.Constant)}
    assert isinstance(fields["verified"], ast.Constant) and fields["verified"].value is False
    assert isinstance(fields["financial_trust_eligible"], ast.Constant) and fields["financial_trust_eligible"].value is False
    assert isinstance(fields["evidence_status"], ast.Constant) and fields["evidence_status"].value == "independent_signature_required"
    assert isinstance(fields["confidence"], ast.Constant) and fields["confidence"].value == 0.0
    assert isinstance(fields["oracle_signature"], ast.Constant) and fields["oracle_signature"].value == ""
