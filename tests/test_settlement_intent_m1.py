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

    def __init__(self, *, root_public_key_b64, root_fingerprint):
        self.root_public_key_b64 = root_public_key_b64
        self.root_fingerprint = root_fingerprint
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

    def compare_and_set_m1_signed_registry(
        self, expected, target, *, signed_manifest
    ):
        current = self.registry_state

        if current == target:
            minimum_revision = current["revision"]
            previous = current["previous_digest"]

        elif current is None:
            minimum_revision = 1
            previous = ZERO_DIGEST

        else:
            minimum_revision = current["revision"] + 1
            previous = current["digest"]

        try:
            verified = EvidenceTrustRegistry.from_signed_manifest(
                signed_manifest,
                root_public_key_b64=self.root_public_key_b64,
                pinned_root_fingerprint=self.root_fingerprint,
                now=NOW,
                minimum_revision=minimum_revision,
                expected_previous_digest=previous,
            )
        except M1Error:
            return False

        verified_target = {
            "revision": verified.revision,
            "digest": verified.manifest_digest,
            "root_fingerprint": verified.root_fingerprint,
            "previous_digest": verified.previous_digest,
        }

        if verified_target != target:
            return False

        if current != target:
            if verified.revision != minimum_revision:
                return False

            if current != expected:
                return False

        return self.compare_and_set_m1_registry(
            expected, verified_target
        )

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

    def compare_and_set_m1_signed_circuit_breaker(
        self, expected, target, *, signed_manifest
    ):
        current_registry = self.registry_state

        if current_registry is None:
            return False

        if not isinstance(target, dict):
            return False

        if set(target) != {"version", "digest", "payload"}:
            return False

        try:
            verified = EvidenceTrustRegistry.from_signed_manifest(
                signed_manifest,
                root_public_key_b64=self.root_public_key_b64,
                pinned_root_fingerprint=self.root_fingerprint,
                now=NOW,
                minimum_revision=current_registry["revision"],
                expected_previous_digest=current_registry["previous_digest"],
            )

            verified.require_current(now=NOW)

            verified_registry = {
                "revision": verified.revision,
                "digest": verified.manifest_digest,
                "root_fingerprint": verified.root_fingerprint,
                "previous_digest": verified.previous_digest,
            }

            if verified_registry != current_registry:
                return False

            payload = target["payload"]

            if not isinstance(payload, dict):
                return False

            if set(payload) != {
                "domain", "state", "version",
                "changed_at", "expires_at",
                "previous_digest", "reason",
                "signatures",
            }:
                return False

            if payload["domain"] != "thronos/m1/circuit-breaker/v1":
                return False

            if type(target["version"]) is not int:
                return False

            if type(payload["version"]) is not int:
                return False

            if not isinstance(payload["signatures"], list):
                return False

            for signature in payload["signatures"]:
                if not isinstance(signature, dict):
                    return False

                if set(signature) != {"key_id", "signature_b64"}:
                    return False

                if not isinstance(signature["key_id"], str):
                    return False

                if not isinstance(signature["signature_b64"], str):
                    return False

            breaker = CircuitBreakerState(
                state=payload["state"],
                version=payload["version"],
                changed_at=payload["changed_at"],
                expires_at=payload["expires_at"],
                previous_digest=payload["previous_digest"],
                reason=payload["reason"],
                signatures=tuple(payload["signatures"]),
            )

            verified_digest = verified.verify_circuit_breaker(
                breaker,
                now=NOW,
            )

            verified_target = {
                "version": breaker.version,
                "digest": verified_digest,
                "payload": breaker.as_record(),
            }

            if verified_target != target:
                return False

        except (M1Error, KeyError, TypeError, ValueError):
            return False

        current = self.breaker_state

        if current != verified_target:
            if current != expected:
                return False

            if current is None:
                if breaker.version != 1:
                    return False

                if breaker.previous_digest != ZERO_DIGEST:
                    return False

            else:
                if breaker.version != current["version"] + 1:
                    return False

                if breaker.previous_digest != current["digest"]:
                    return False

        return self.compare_and_set_m1_circuit_breaker(
            expected,
            verified_target,
        )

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
    witness_root_public = root_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    witness = SyntheticWitness(
        root_public_key_b64=base64.b64encode(
            witness_root_public
        ).decode("ascii"),
        root_fingerprint=hashlib.sha256(
            witness_root_public
        ).hexdigest(),
    )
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


@pytest.mark.parametrize("mutation", [
    "forged_signature",
    "wrong_root",
    "modified_manifest",
    "target_digest",
    "missing_signature",
])
def test_m1_s2_signed_registry_replay_rejects_tampering(rig, mutation):
    from copy import deepcopy

    registry = rig["monitor"].trust_registry
    witness = rig["witness"]

    manifest = registry.export_signed_manifest()

    target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    assert witness.compare_and_set_m1_signed_registry(
        None, target, signed_manifest=manifest
    ) is True

    baseline = deepcopy(witness.read_m1_registry_state())
    bad_manifest = deepcopy(manifest)
    bad_target = deepcopy(target)

    if mutation == "forged_signature":
        bad_manifest["signature_b64"] = base64.b64encode(
            bytes(64)
        ).decode("ascii")

    elif mutation == "wrong_root":
        foreign_root = Ed25519PrivateKey.generate()

        bad_manifest, foreign_registry = make_registry_manifest(
            rig["records"],
            foreign_root,
            governance_keys=rig["governance_records"],
        )

        bad_target = {
            "revision": foreign_registry.revision,
            "digest": foreign_registry.manifest_digest,
            "root_fingerprint": foreign_registry.root_fingerprint,
            "previous_digest": foreign_registry.previous_digest,
        }

    elif mutation == "modified_manifest":
        bad_manifest["expires_at"] += 1

    elif mutation == "target_digest":
        bad_target["digest"] = ZERO_DIGEST

    elif mutation == "missing_signature":
        del bad_manifest["signature_b64"]

    assert witness.compare_and_set_m1_signed_registry(
        baseline,
        bad_target,
        signed_manifest=bad_manifest,
    ) is False

    assert witness.read_m1_registry_state() == baseline

    assert witness.compare_and_set_m1_signed_registry(
        baseline,
        target,
        signed_manifest=manifest,
    ) is True


def test_m1_s2_registry_missing_signed_interface_fails_closed(rig):
    from unittest.mock import patch

    witness = rig["witness"]

    with patch.object(
        witness,
        "compare_and_set_m1_signed_registry",
        None,
    ):
        with pytest.raises(
            M1Error,
            match="EVIDENCE_SIGNED_REGISTRY_WITNESS_REQUIRED",
        ):
            propose(rig)

    assert witness.read_m1_registry_state() is None



def test_m1_s2_real_mtls_registry_ack_loss_recovery(rig, tmp_path):
    import threading
    from unittest.mock import patch
    from cryptography.hazmat.primitives.asymmetric import rsa

    from test_m1_s1_witness import _cert, _key_pem, _hash

    from services.m1_s1_witness import (
        M1HttpsWitnessClient,
        M1WitnessError,
    )

    from thronos_regtest_settlement.witness import (
        build_witness_server,
    )

    path = tmp_path / "mtls-recovery"
    path.mkdir()

    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    ca_cert = _cert(
        "THRONOS recovery test CA",
        ca_key.public_key(),
        None,
        ca_key,
        ca=True,
    )

    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    server_cert = _cert(
        "localhost",
        server_key.public_key(),
        ca_cert,
        ca_key,
        server=True,
    )

    client_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    client_cert = _cert(
        "thronos-m1-evidence-monitor",
        client_key.public_key(),
        ca_cert,
        ca_key,
    )

    paths = {
        "ca": path / "ca.pem",
        "server_cert": path / "server.pem",
        "server_key": path / "server.key",
        "client_cert": path / "client.pem",
        "client_key": path / "client.key",
    }

    paths["ca"].write_bytes(
        ca_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_cert"].write_bytes(
        server_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_key"].write_bytes(
        _key_pem(server_key)
    )

    paths["client_cert"].write_bytes(
        client_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["client_key"].write_bytes(
        _key_pem(client_key)
    )

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    server = build_witness_server(
        str(path / "witness.sqlite3"),
        "127.0.0.1",
        0,
        str(paths["server_cert"]),
        str(paths["server_key"]),
        str(paths["ca"]),
        expected_m1_client_cn="thronos-m1-evidence-monitor",
        expected_m1_client_sha256=_hash(
            client_cert.public_bytes(serialization.Encoding.DER)
        ),
        m1_root_public_key_b64=root_b64,
        m1_root_fingerprint=root_pin,
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )

    thread.start()

    try:
        config = {
            "base_url": (
                f"https://127.0.0.1:{server.server_address[1]}"
            ),
            "ca_file": paths["ca"],
            "ca_sha256": _hash(paths["ca"].read_bytes()),
            "server_cert_sha256": _hash(
                server_cert.public_bytes(
                    serialization.Encoding.DER
                )
            ),
            "client_cert": paths["client_cert"],
            "client_key": paths["client_key"],
        }

        client = M1HttpsWitnessClient(**config)

        registry = rig["monitor"].trust_registry

        monitor = SettlementIntentMonitor(
            policy=rig["policy"],
            trust_registry=registry,
            store=rig["store"],
            witness=client,
        )

        envelopes = make_envelopes(rig)
        breaker = make_breaker(rig)

        assert client.read_m1_registry_state() is None

        original_write = (
            client.compare_and_set_m1_signed_registry
        )

        completed = []

        def commit_then_lose_ack(*args, **kwargs):
            result = original_write(*args, **kwargs)

            assert result is True

            completed.append(True)

            raise M1WitnessError(
                "synthetic_ack_loss_after_remote_commit"
            )

        with patch("time.time", return_value=NOW):
            with patch.object(
                client,
                "compare_and_set_m1_signed_registry",
                side_effect=commit_then_lose_ack,
            ):
                with pytest.raises(M1Error):
                    monitor.propose(
                        rig["candidate"],
                        envelopes,
                        circuit_breaker=breaker,
                        now=NOW,
                    )

            assert completed == [True]

            remote = client.read_m1_registry_state()

            assert remote["revision"] == registry.revision
            assert remote["digest"] == registry.manifest_digest
            assert remote["root_fingerprint"] == root_pin

            local = rig["store"].m1_control_state(
                "evidence_registry"
            )

            assert local is not None
            assert local["digest"] == remote["digest"]
            assert local["witness_acked"] is False

            assert (
                rig["store"].latest_m1_settlement_proposal()
                is None
            )

            print("PASS: REMOTE COMMIT WITH LOST ACK")
            print("PASS: LOCAL STATE REMAINS UNACKNOWLEDGED")
            print("PASS: NO PREMATURE PROPOSAL")

            restarted_store = BtcObserverStore(
                rig["store"].db_path
            )

            restarted_client = M1HttpsWitnessClient(
                **config
            )

            restarted = SettlementIntentMonitor(
                policy=rig["policy"],
                trust_registry=registry,
                store=restarted_store,
                witness=restarted_client,
            )

            with patch.object(
                restarted_client,
                "compare_and_set_m1_signed_registry",
                wraps=(
                    restarted_client
                    .compare_and_set_m1_signed_registry
                ),
            ) as replay:

                proposal = restarted.propose(
                    rig["candidate"],
                    envelopes,
                    circuit_breaker=breaker,
                    now=NOW,
                )

                assert replay.call_count >= 1

                for call in replay.call_args_list:
                    assert (
                        call.kwargs["signed_manifest"]
                        == registry.export_signed_manifest()
                    )

            recovered = restarted_store.m1_control_state(
                "evidence_registry"
            )

            assert recovered["witness_acked"] is True

            assert (
                restarted_client.read_m1_registry_state()
                == remote
            )

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            assert proposal.payload["authorization_grant"] is None
            assert proposal.payload["reservation"] is None
            assert proposal.payload["execution"] is None

            assert (
                restarted.load_proposal(proposal.proposal_hash)
                == proposal
            )

            assert len(restarted_client.source_ids()) == 2

            print("PASS: SIGNED REPLAY VERIFIED")
            print("PASS: LOCAL ACK RECOVERED")
            print("PASS: REMOTE REVISION UNCHANGED")
            print("PASS: DURABLE PROPOSAL RECOVERED")
            print("PASS: PROPOSAL REMAINS NON-EXECUTABLE")

    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not thread.is_alive()

    (path / "witness.sqlite3").unlink()

    print("PASS: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 07E REAL MTLS RECOVERY PASS")



def test_m1_s2_independent_signed_circuit_breaker(rig, tmp_path):
    from copy import deepcopy
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    root_key = Ed25519PrivateKey.generate()

    governance_keys = [
        Ed25519PrivateKey.generate(),
        Ed25519PrivateKey.generate(),
    ]

    governance_records = make_governance_records(
        governance_keys
    )

    manifest, registry = make_registry_manifest(
        rig["records"],
        root_key,
        governance_keys=governance_records,
    )

    root_public = root_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(
        root_public
    ).decode("ascii")

    root_pin = hashlib.sha256(root_public).hexdigest()

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    def make_target(version, previous, *,
                    state="closed", signers=(0, 1),
                    changed_at=NOW):

        breaker = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=changed_at,
            expires_at=changed_at + 90,
            previous_digest=previous,
            reason="M1-S2 acceptance vector",
        )

        signatures = tuple(
            {
                "key_id": governance_records[i].key_id,
                "signature_b64": base64.b64encode(
                    governance_keys[i].sign(
                        breaker.signing_bytes()
                    )
                ).decode("ascii"),
            }
            for i in signers
        )

        breaker = replace(
            breaker,
            signatures=signatures,
        )

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    path = tmp_path / "signed-breaker.sqlite3"
    store = SQLiteWitness(path)

    def commit(expected, target, **overrides):
        config = {
            "signed_manifest": manifest,
            "root_public_key_b64": root_b64,
            "pinned_root_fingerprint": root_pin,
        }

        config.update(overrides)

        return store.m1_compare_and_set_signed_circuit_breaker(
            expected,
            target,
            **config,
        )

    def reject(expected, target, **overrides):
        before = store.m1_read_circuit_breaker()

        with pytest.raises(ContractError):
            commit(expected, target, **overrides)

        assert store.m1_read_circuit_breaker() == before
        assert not store.db.in_transaction

    try:
        with patch("time.time", return_value=NOW):

            # 1. Missing registry must fail closed.

            first = make_target(1, ZERO_DIGEST)

            reject(None, first)

            assert store.m1_read_circuit_breaker() is None

            print("PASS 1: MISSING REGISTRY REJECTED")

            # 2. Initialize verified registry.

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                root_public_key_b64=root_b64,
                pinned_root_fingerprint=root_pin,
            ) is True

            assert store.m1_read_registry_state() == registry_target

            print("PASS 2: SIGNED REGISTRY INITIALIZED")

            # 3. CLOSED requires two independent signatures.

            insufficient = make_target(
                1, ZERO_DIGEST, signers=(0,)
            )

            reject(None, insufficient)

            print("PASS 3: INSUFFICIENT CLOSED APPROVALS REJECTED")

            # 4. Valid CLOSED genesis.

            assert commit(None, first) is True

            assert store.m1_read_circuit_breaker() == first

            print("PASS 4: VALID SIGNED CLOSED ACCEPTED")

            # 5. Verified idempotent replay.

            assert commit(first, first) is True

            print("PASS 5: VERIFIED IDEMPOTENT REPLAY")

            # 6. Forged signature with unchanged digest.

            forged = deepcopy(first)

            forged["payload"]["signatures"][0][
                "signature_b64"
            ] = base64.b64encode(bytes(64)).decode("ascii")

            assert forged["digest"] == first["digest"]

            reject(first, forged)

            print("PASS 6: FORGED SAME-DIGEST REPLAY REJECTED")

            # 7. Duplicate signer rejection.

            duplicate = make_target(
                2, first["digest"], signers=(0, 0)
            )

            reject(first, duplicate)

            print("PASS 7: DUPLICATE SIGNER REJECTED")

            # 8. Incorrect target digest.

            second = make_target(
                2,
                first["digest"],
                state="open",
                signers=(0,),
            )

            wrong_digest = deepcopy(second)
            wrong_digest["digest"] = ZERO_DIGEST

            reject(first, wrong_digest)

            print("PASS 8: TARGET DIGEST MISMATCH REJECTED")

            # 9. Incorrect independent root pin.

            reject(
                first,
                second,
                pinned_root_fingerprint=ZERO_DIGEST,
            )

            print("PASS 9: WRONG ROOT PIN REJECTED")

            # 10. OPEN requires one valid governance signature.

            assert commit(first, second) is True

            assert store.m1_read_circuit_breaker() == second

            print("PASS 10: SINGLE-SIGNATURE OPEN ACCEPTED")

            # 11. Rollback must be rejected.

            assert store.m1_read_circuit_breaker() == second

            try:
                rollback = commit(second, first)
            except ContractError:
                rollback = False

            assert rollback is False
            assert store.m1_read_circuit_breaker() == second
            assert not store.db.in_transaction

            print("PASS 11: CIRCUIT BREAKER ROLLBACK REJECTED")

            # 12. Expired circuit breaker.

            expired = make_target(
                3,
                second["digest"],
                changed_at=NOW - 100,
            )

            reject(second, expired)

            print("PASS 12: EXPIRED BREAKER REJECTED")

            # 13. Expiration after CAS but before COMMIT.

            third = make_target(3, second["digest"])

            original_cas = store._m1_circuit_breaker_cas_locked
            clock = [NOW]

            def expire_after_cas(*args, **kwargs):
                result = original_cas(*args, **kwargs)
                assert result is True
                clock[0] = NOW + 91
                return result

            with patch("time.time", side_effect=lambda: clock[0]):
                with patch.object(
                    store,
                    "_m1_circuit_breaker_cas_locked",
                    side_effect=expire_after_cas,
                ):
                    reject(second, third)

            assert store.m1_read_circuit_breaker() == second

            print("PASS 13: PRE-COMMIT EXPIRATION ROLLBACK")

            # 14. Durable state after reopening.

            store.db.close()
            store = SQLiteWitness(path)

            assert store.m1_read_circuit_breaker() == second
            assert store.m1_read_registry_state() == registry_target

            print("PASS 14: DURABLE STATE AFTER REOPEN")

            # 15. Fresh advancement after rollback.

            assert commit(second, third) is True

            assert store.m1_read_circuit_breaker() == third

            print("PASS 15: FRESH ADVANCEMENT AFTER ROLLBACK")

            # 16. SQLite integrity.

            assert not store.db.in_transaction

            integrity = store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

            assert integrity == "ok"

            print("PASS 16: SQLITE INTEGRITY VERIFIED")

    finally:
        store.db.close()

    path.unlink()

    print("PATCH 08D.2 CRYPTOGRAPHIC ACCEPTANCE: 16/16 PASS")



def test_m1_s2_real_mtls_signed_circuit_breaker(rig, tmp_path):
    import http.client
    import threading
    import ssl

    from copy import deepcopy
    from unittest.mock import patch

    from cryptography.hazmat.primitives.asymmetric import rsa
    from test_m1_s1_witness import _cert, _key_pem, _hash

    from services.m1_s1_witness import (
        M1HttpsWitnessClient,
        M1WitnessError,
    )

    from thronos_regtest_settlement.witness import (
        build_witness_server,
    )

    path = tmp_path / "signed-breaker-mtls"
    path.mkdir()

    root = Ed25519PrivateKey.generate()

    governance = [
        Ed25519PrivateKey.generate(),
        Ed25519PrivateKey.generate(),
    ]

    records = make_governance_records(governance)

    manifest, registry = make_registry_manifest(
        rig["records"],
        root,
        governance_keys=records,
    )

    root_public = root.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    def make_target(version, previous, *,
                    state="closed", signers=(0, 1)):

        breaker = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=NOW,
            expires_at=NOW + 90,
            previous_digest=previous,
            reason="M1-S2 real mTLS acceptance",
        )

        signatures = tuple(
            {
                "key_id": records[i].key_id,
                "signature_b64": base64.b64encode(
                    governance[i].sign(
                        breaker.signing_bytes()
                    )
                ).decode("ascii"),
            }
            for i in signers
        )

        breaker = replace(
            breaker,
            signatures=signatures,
        )

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    ca = _cert(
        "THRONOS breaker test CA",
        ca_key.public_key(),
        None,
        ca_key,
        ca=True,
    )

    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    server_cert = _cert(
        "localhost",
        server_key.public_key(),
        ca,
        ca_key,
        server=True,
    )

    client_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    client_cert = _cert(
        "thronos-m1-evidence-monitor",
        client_key.public_key(),
        ca,
        ca_key,
    )

    wrong_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    wrong_cert = _cert(
        "thronos-m1-evidence-monitor",
        wrong_key.public_key(),
        ca,
        ca_key,
    )

    (path / "ca.pem").write_bytes(
        ca.public_bytes(serialization.Encoding.PEM)
    )

    for name, cert, key in [
        ("server", server_cert, server_key),
        ("client", client_cert, client_key),
        ("wrong", wrong_cert, wrong_key),
    ]:
        (path / (name + ".pem")).write_bytes(
            cert.public_bytes(serialization.Encoding.PEM)
        )

        (path / (name + ".key")).write_bytes(
            _key_pem(key)
        )

    server = build_witness_server(
        str(path / "witness.sqlite3"),
        "127.0.0.1",
        0,
        str(path / "server.pem"),
        str(path / "server.key"),
        str(path / "ca.pem"),
        expected_m1_client_cn="thronos-m1-evidence-monitor",
        expected_m1_client_sha256=_hash(
            client_cert.public_bytes(
                serialization.Encoding.DER
            )
        ),
        m1_root_public_key_b64=root_b64,
        m1_root_fingerprint=root_pin,
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )

    thread.start()

    try:
        port = server.server_address[1]

        client = M1HttpsWitnessClient(
            f"https://127.0.0.1:{port}",
            ca_file=path / "ca.pem",
            ca_sha256=_hash(
                (path / "ca.pem").read_bytes()
            ),
            server_cert_sha256=_hash(
                server_cert.public_bytes(
                    serialization.Encoding.DER
                )
            ),
            client_cert=path / "client.pem",
            client_key=path / "client.key",
        )

        def post(endpoint, payload, *,
                 identity="client",
                 tls_version=ssl.TLSVersion.TLSv1_3):

            context = ssl.create_default_context(
                cafile=str(path / "ca.pem")
            )

            context.minimum_version = tls_version
            context.maximum_version = tls_version

            context.load_cert_chain(
                str(path / (identity + ".pem")),
                str(path / (identity + ".key")),
            )

            connection = http.client.HTTPSConnection(
                "127.0.0.1",
                port,
                context=context,
                timeout=5,
            )

            try:
                connection.request(
                    "POST",
                    endpoint,
                    body=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                    },
                )

                response = connection.getresponse()

                return (
                    response.status,
                    json.loads(response.read()),
                )

            finally:
                connection.close()

        endpoint = "/m1/v2/circuit-breaker"

        def request(expected, target):
            return {
                "expected": expected,
                "target": target,
                "signed_manifest": manifest,
            }

        def reject(expected, target, payload, **kwargs):

            baseline = client.read_m1_circuit_breaker()

            status, body = post(
                endpoint,
                payload,
                **kwargs,
            )

            assert status in {400, 403, 409}
            assert body.get("ok") is False
            assert body.get("breaker_verified") is not True

            assert (
                client.read_m1_circuit_breaker()
                == baseline
            )

            return status

        with patch("time.time", return_value=NOW):

            # 1. Signed registry initialization.

            assert client.compare_and_set_m1_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
            ) is True

            print("PASS 1: SIGNED REGISTRY INITIALIZED")

            # 2. Valid CLOSED through real mTLS.

            first = make_target(1, ZERO_DIGEST)

            assert client.compare_and_set_m1_signed_circuit_breaker(
                None,
                first,
                signed_manifest=manifest,
            ) is True

            assert client.read_m1_circuit_breaker() == first

            print("PASS 2: SIGNED CLOSED VIA MTLS")

            # 3. Verified replay.

            assert client.compare_and_set_m1_signed_circuit_breaker(
                first,
                first,
                signed_manifest=manifest,
            ) is True

            print("PASS 3: VERIFIED HTTP REPLAY")

            # 4. Legacy HTTP writes blocked.

            second = make_target(
                2,
                first["digest"],
                state="open",
                signers=(0,),
            )

            status, body = post(
                "/m1/v1/circuit-breaker",
                {
                    "expected": first,
                    "target": second,
                },
            )

            assert status == 403
            assert body.get("ok") is False
            assert client.read_m1_circuit_breaker() == first

            print("PASS 4: LEGACY HTTP WRITE BLOCKED")

            # 5. Missing manifest.

            reject(
                first,
                second,
                {
                    "expected": first,
                    "target": second,
                },
            )

            print("PASS 5: MISSING MANIFEST REJECTED")

            # 6. Forged same-digest replay.

            forged = deepcopy(first)

            forged["payload"]["signatures"][0][
                "signature_b64"
            ] = base64.b64encode(bytes(64)).decode("ascii")

            assert forged["digest"] == first["digest"]

            reject(
                first,
                forged,
                request(first, forged),
            )

            print("PASS 6: FORGED REPLAY REJECTED")

            # 7. Missing governance signatures.

            unsigned = deepcopy(second)
            unsigned["payload"]["signatures"] = []

            reject(
                first,
                unsigned,
                request(first, unsigned),
            )

            print("PASS 7: UNSIGNED BREAKER REJECTED")

            # 8. Wrong client certificate.

            assert reject(
                first,
                second,
                request(first, second),
                identity="wrong",
            ) == 403

            print("PASS 8: WRONG CLIENT PIN REJECTED")

            # 9. TLS 1.2 rejected for M1 writes.

            assert reject(
                first,
                second,
                request(first, second),
                tls_version=ssl.TLSVersion.TLSv1_2,
            ) == 403

            print("PASS 9: TLS 1.2 WRITE REJECTED")

            # 10. Unexpected request fields.

            unexpected = request(first, second)
            unexpected["extra"] = True

            assert reject(
                first,
                second,
                unexpected,
            ) == 400

            print("PASS 10: EXTRA REQUEST FIELD REJECTED")

            # 11. Valid emergency OPEN.

            assert client.compare_and_set_m1_signed_circuit_breaker(
                first,
                second,
                signed_manifest=manifest,
            ) is True

            assert client.read_m1_circuit_breaker() == second

            print("PASS 11: SIGNED OPEN VIA MTLS")

            # 12. Rollback rejected.

            reject(
                second,
                first,
                request(second, first),
            )

            print("PASS 12: HTTP ROLLBACK REJECTED")

            # 13. Final state and registry unchanged.

            assert client.read_m1_circuit_breaker() == second
            assert client.read_m1_registry_state() == registry_target

            print("PASS 13: FINAL DURABLE STATE VERIFIED")

    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not thread.is_alive()

    (path / "witness.sqlite3").unlink()

    print("PASS 14: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 08E.5 MTLS ACCEPTANCE: 14/14 PASS")



def test_m1_s2_real_mtls_breaker_ack_loss_recovery(rig, tmp_path):
    import threading
    from unittest.mock import patch
    from cryptography.hazmat.primitives.asymmetric import rsa

    from test_m1_s1_witness import _cert, _key_pem, _hash

    from services.m1_s1_witness import (
        M1HttpsWitnessClient,
        M1WitnessError,
    )

    from thronos_regtest_settlement.witness import (
        build_witness_server,
    )

    path = tmp_path / "mtls-breaker-recovery"
    path.mkdir()

    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    ca_cert = _cert(
        "THRONOS breaker recovery test CA",
        ca_key.public_key(),
        None,
        ca_key,
        ca=True,
    )

    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    server_cert = _cert(
        "localhost",
        server_key.public_key(),
        ca_cert,
        ca_key,
        server=True,
    )

    client_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    client_cert = _cert(
        "thronos-m1-evidence-monitor",
        client_key.public_key(),
        ca_cert,
        ca_key,
    )

    paths = {
        "ca": path / "ca.pem",
        "server_cert": path / "server.pem",
        "server_key": path / "server.key",
        "client_cert": path / "client.pem",
        "client_key": path / "client.key",
    }

    paths["ca"].write_bytes(
        ca_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_cert"].write_bytes(
        server_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_key"].write_bytes(
        _key_pem(server_key)
    )

    paths["client_cert"].write_bytes(
        client_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["client_key"].write_bytes(
        _key_pem(client_key)
    )

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    server = build_witness_server(
        str(path / "witness.sqlite3"),
        "127.0.0.1",
        0,
        str(paths["server_cert"]),
        str(paths["server_key"]),
        str(paths["ca"]),
        expected_m1_client_cn="thronos-m1-evidence-monitor",
        expected_m1_client_sha256=_hash(
            client_cert.public_bytes(serialization.Encoding.DER)
        ),
        m1_root_public_key_b64=root_b64,
        m1_root_fingerprint=root_pin,
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )

    thread.start()

    try:
        config = {
            "base_url": (
                f"https://127.0.0.1:{server.server_address[1]}"
            ),
            "ca_file": paths["ca"],
            "ca_sha256": _hash(paths["ca"].read_bytes()),
            "server_cert_sha256": _hash(
                server_cert.public_bytes(
                    serialization.Encoding.DER
                )
            ),
            "client_cert": paths["client_cert"],
            "client_key": paths["client_key"],
        }

        client = M1HttpsWitnessClient(**config)

        registry = rig["monitor"].trust_registry

        monitor = SettlementIntentMonitor(
            policy=rig["policy"],
            trust_registry=registry,
            store=rig["store"],
            witness=client,
        )

        envelopes = make_envelopes(rig)
        breaker = make_breaker(rig)

        assert client.read_m1_registry_state() is None
        assert client.read_m1_circuit_breaker() is None

        original_write = (
            client.compare_and_set_m1_signed_circuit_breaker
        )

        completed = []

        def commit_then_lose_ack(*args, **kwargs):
            result = original_write(*args, **kwargs)

            assert result is True

            completed.append(True)

            raise M1WitnessError(
                "synthetic_breaker_ack_loss_after_remote_commit"
            )

        with patch("time.time", return_value=NOW):
            with patch.object(
                client,
                "compare_and_set_m1_signed_circuit_breaker",
                side_effect=commit_then_lose_ack,
            ):
                with pytest.raises(M1Error):
                    monitor.propose(
                        rig["candidate"],
                        envelopes,
                        circuit_breaker=breaker,
                        now=NOW,
                    )

            assert completed == [True]

            remote_registry = client.read_m1_registry_state()

            assert remote_registry is not None
            assert remote_registry["revision"] == registry.revision
            assert remote_registry["digest"] == registry.manifest_digest
            assert remote_registry["root_fingerprint"] == root_pin

            registry_local = rig["store"].m1_control_state(
                "evidence_registry"
            )

            assert registry_local is not None
            assert registry_local["witness_acked"] is True

            print("PASS: REGISTRY ALREADY ACKNOWLEDGED")

            remote = client.read_m1_circuit_breaker()

            assert remote is not None
            assert remote["version"] == breaker.version
            assert remote["digest"] == breaker.digest
            assert remote["payload"] == breaker.as_record()

            print("PASS: EXACT REMOTE BREAKER COMMIT")

            local = rig["store"].m1_control_state(
                "circuit_breaker"
            )

            assert local is not None
            assert local["version"] == remote["version"]
            assert local["digest"] == remote["digest"]
            assert local["payload"] == remote["payload"]
            assert local["witness_acked"] is False

            assert (
                rig["store"].latest_m1_settlement_proposal()
                is None
            )

            print("PASS: REMOTE COMMIT WITH LOST ACK")
            print("PASS: LOCAL STATE REMAINS UNACKNOWLEDGED")
            print("PASS: NO PREMATURE PROPOSAL")

            assert client.source_ids() == ()

            print("PASS: NO PREMATURE EVIDENCE CHECKPOINT")

            restarted_store = BtcObserverStore(
                rig["store"].db_path
            )

            restarted_client = M1HttpsWitnessClient(
                **config
            )

            restarted = SettlementIntentMonitor(
                policy=rig["policy"],
                trust_registry=registry,
                store=restarted_store,
                witness=restarted_client,
            )

            with patch.object(
                restarted_client,
                "compare_and_set_m1_signed_circuit_breaker",
                wraps=(
                    restarted_client
                    .compare_and_set_m1_signed_circuit_breaker
                ),
            ) as replay:

                proposal = restarted.propose(
                    rig["candidate"],
                    envelopes,
                    circuit_breaker=breaker,
                    now=NOW,
                )

                assert replay.call_count >= 1

                for call in replay.call_args_list:
                    assert (
                        call.kwargs["signed_manifest"]
                        == registry.export_signed_manifest()
                    )

                    assert call.args[1] == remote

            print("PASS: EXACT SIGNED BREAKER REPLAY")

            recovered = restarted_store.m1_control_state(
                "circuit_breaker"
            )

            assert recovered["witness_acked"] is True
            assert recovered["version"] == remote["version"]
            assert recovered["digest"] == remote["digest"]
            assert recovered["payload"] == remote["payload"]

            assert (
                restarted_client.read_m1_circuit_breaker()
                == remote
            )

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            assert proposal.payload["authorization_grant"] is None
            assert proposal.payload["reservation"] is None
            assert proposal.payload["execution"] is None

            assert (
                restarted.load_proposal(proposal.proposal_hash)
                == proposal
            )

            assert len(restarted_client.source_ids()) == 2

            print("PASS: SIGNED REPLAY VERIFIED")
            print("PASS: LOCAL ACK RECOVERED")
            assert (
                restarted_client.read_m1_registry_state()
                == remote_registry
            )

            print("PASS: REMOTE BREAKER VERSION UNCHANGED")
            print("PASS: REMOTE REGISTRY UNCHANGED")
            print("PASS: DURABLE PROPOSAL RECOVERED")
            print("PASS: PROPOSAL REMAINS NON-EXECUTABLE")

    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not thread.is_alive()

    (path / "witness.sqlite3").unlink()

    print("PASS: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 08F.5B REAL MTLS BREAKER RECOVERY PASS")


def test_m1_s2_independent_governance_rotation(rig, tmp_path):
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    root_key = Ed25519PrivateKey.generate()

    root_public = root_key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    private_keys = [
        Ed25519PrivateKey.generate()
        for _ in range(3)
    ]

    records = make_governance_records(private_keys)

    manifest1, registry1 = make_registry_manifest(
        rig["records"],
        root_key,
        governance_keys=records[:2],
    )

    rotated_records = [
        records[0],
        replace(records[1], status="revoked"),
        records[2],
    ]

    manifest2, registry2 = make_registry_manifest(
        rig["records"],
        root_key,
        governance_keys=rotated_records,
        revision=2,
        previous=registry1.manifest_digest,
    )

    def registry_target(registry):
        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    target1 = registry_target(registry1)
    target2 = registry_target(registry2)

    def make_target(version, previous, *,
                    state="closed", signers=(0, 1)):

        breaker = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=NOW,
            expires_at=NOW + 90,
            previous_digest=previous,
            reason="M1-S2 governance rotation",
        )

        signatures = tuple(
            {
                "key_id": records[i].key_id,
                "signature_b64": base64.b64encode(
                    private_keys[i].sign(
                        breaker.signing_bytes()
                    )
                ).decode("ascii"),
            }
            for i in signers
        )

        breaker = replace(
            breaker,
            signatures=signatures,
        )

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    path = tmp_path / "governance-rotation.sqlite3"
    store = SQLiteWitness(path)

    def commit_registry(expected, target, manifest):
        return store.m1_compare_and_set_signed_registry(
            expected,
            target,
            signed_manifest=manifest,
            root_public_key_b64=root_b64,
            pinned_root_fingerprint=root_pin,
        )

    def commit_breaker(expected, target, manifest):
        return store.m1_compare_and_set_signed_circuit_breaker(
            expected,
            target,
            signed_manifest=manifest,
            root_public_key_b64=root_b64,
            pinned_root_fingerprint=root_pin,
        )

    def reject(expected, target, manifest, cause=None):
        before_breaker = store.m1_read_circuit_breaker()
        before_registry = store.m1_read_registry_state()

        with pytest.raises(ContractError) as error:
            commit_breaker(expected, target, manifest)

        if cause is not None:
            assert error.value.__cause__ is not None
            assert str(error.value.__cause__) == cause

        assert store.m1_read_circuit_breaker() == before_breaker
        assert store.m1_read_registry_state() == before_registry
        assert not store.db.in_transaction

    try:
        with patch("time.time", return_value=NOW):

            # 1. Initialize registry revision 1.

            assert commit_registry(
                None, target1, manifest1
            ) is True

            assert store.m1_read_registry_state() == target1

            print("PASS 1: SIGNED REGISTRY REVISION 1")

            # 2. A+B valid under revision 1.

            first = make_target(1, ZERO_DIGEST)

            assert commit_breaker(
                None, first, manifest1
            ) is True

            assert store.m1_read_circuit_breaker() == first

            print("PASS 2: ORIGINAL GOVERNANCE QUORUM")

            # 3. Revoke B and enroll C.

            assert commit_registry(
                target1, target2, manifest2
            ) is True

            assert store.m1_read_registry_state() == target2

            print("PASS 3: SIGNED REGISTRY ROTATION")

            # 4. Old registry cannot authorize replay.

            reject(first, first, manifest1)

            print("PASS 4: OLD REGISTRY REJECTED")

            # 5. Previously valid A+B cannot be replayed.

            reject(
                first,
                first,
                manifest2,
                cause="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            )

            print("PASS 5: REVOKED HISTORICAL REPLAY REJECTED")

            # 6. Fresh CLOSED signed by A+B.

            invalid_closed = make_target(
                2, first["digest"], signers=(0, 1)
            )

            reject(
                first,
                invalid_closed,
                manifest2,
                cause="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            )

            print("PASS 6: REVOKED CLOSED SIGNER REJECTED")

            # 7. OPEN signed by revoked B.

            invalid_open = make_target(
                2,
                first["digest"],
                state="open",
                signers=(1,),
            )

            reject(
                first,
                invalid_open,
                manifest2,
                cause="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            )

            print("PASS 7: REVOKED OPEN SIGNER REJECTED")

            # 8. CLOSED requires two active signers.

            insufficient = make_target(
                2, first["digest"], signers=(0,)
            )

            reject(
                first,
                insufficient,
                manifest2,
                cause="CIRCUIT_BREAKER_APPROVALS_INSUFFICIENT",
            )

            print("PASS 8: INSUFFICIENT ACTIVE QUORUM REJECTED")

            # 9. Active A can OPEN.

            second = make_target(
                2,
                first["digest"],
                state="open",
                signers=(0,),
            )

            assert commit_breaker(
                first, second, manifest2
            ) is True

            assert store.m1_read_circuit_breaker() == second

            print("PASS 9: ACTIVE SIGNER OPEN ACCEPTED")

            # 10. Active A+C can CLOSE.

            third = make_target(
                3, second["digest"], signers=(0, 2)
            )

            assert commit_breaker(
                second, third, manifest2
            ) is True

            assert store.m1_read_circuit_breaker() == third

            print("PASS 10: ROTATED GOVERNANCE QUORUM ACCEPTED")

            # 11. Registry downgrade remains blocked.

            try:
                rollback = commit_registry(
                    target2, target1, manifest1
                )
            except ContractError:
                rollback = False

            assert rollback is False
            assert store.m1_read_registry_state() == target2
            assert store.m1_read_circuit_breaker() == third
            assert not store.db.in_transaction

            print("PASS 11: REGISTRY DOWNGRADE REJECTED")

            # 12. Durable rotation after reopening.

            store.db.close()
            store = SQLiteWitness(path)

            assert store.m1_read_registry_state() == target2
            assert store.m1_read_circuit_breaker() == third

            print("PASS 12: ROTATED STATE DURABLE")

            # 13. Verified replay under current governance.

            assert commit_breaker(
                third, third, manifest2
            ) is True

            assert store.m1_read_circuit_breaker() == third

            print("PASS 13: CURRENT GOVERNANCE REPLAY VERIFIED")

            # 14. Revocation persists after reopening.

            revoked = make_target(
                4, third["digest"], signers=(0, 1)
            )

            reject(
                third,
                revoked,
                manifest2,
                cause="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            )

            print("PASS 14: REVOCATION SURVIVES REOPEN")

            # 15. Database integrity.

            assert not store.db.in_transaction

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            print("PASS 15: SQLITE INTEGRITY VERIFIED")

    finally:
        store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 16: SQLITE HANDLE RELEASED")
    print("PATCH 09B GOVERNANCE ROTATION ACCEPTANCE: 16/16 PASS")


def test_m1_s2_real_mtls_governance_rotation(rig, tmp_path):
    import http.client
    import threading
    import ssl

    from copy import deepcopy
    from unittest.mock import patch

    from cryptography.hazmat.primitives.asymmetric import rsa
    from test_m1_s1_witness import _cert, _key_pem, _hash

    from services.m1_s1_witness import (
        M1HttpsWitnessClient,
        M1WitnessError,
    )

    from thronos_regtest_settlement.witness import (
        build_witness_server,
    )

    path = tmp_path / "governance-rotation-mtls"
    path.mkdir()

    root = Ed25519PrivateKey.generate()

    governance = [
        Ed25519PrivateKey.generate(),
        Ed25519PrivateKey.generate(),
    ]

    governance.append(Ed25519PrivateKey.generate())
    records = make_governance_records(governance)

    manifest, registry = make_registry_manifest(
        rig["records"],
        root,
        governance_keys=records[:2],
    )

    root_public = root.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    def make_target(version, previous, *,
                    state="closed", signers=(0, 1)):

        breaker = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=NOW,
            expires_at=NOW + 90,
            previous_digest=previous,
            reason="M1-S2 governance rotation mTLS",
        )

        signatures = tuple(
            {
                "key_id": records[i].key_id,
                "signature_b64": base64.b64encode(
                    governance[i].sign(
                        breaker.signing_bytes()
                    )
                ).decode("ascii"),
            }
            for i in signers
        )

        breaker = replace(
            breaker,
            signatures=signatures,
        )

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    ca = _cert(
        "THRONOS governance rotation test CA",
        ca_key.public_key(),
        None,
        ca_key,
        ca=True,
    )

    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    server_cert = _cert(
        "localhost",
        server_key.public_key(),
        ca,
        ca_key,
        server=True,
    )

    client_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    client_cert = _cert(
        "thronos-m1-evidence-monitor",
        client_key.public_key(),
        ca,
        ca_key,
    )

    wrong_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    wrong_cert = _cert(
        "thronos-m1-evidence-monitor",
        wrong_key.public_key(),
        ca,
        ca_key,
    )

    (path / "ca.pem").write_bytes(
        ca.public_bytes(serialization.Encoding.PEM)
    )

    for name, cert, key in [
        ("server", server_cert, server_key),
        ("client", client_cert, client_key),
        ("wrong", wrong_cert, wrong_key),
    ]:
        (path / (name + ".pem")).write_bytes(
            cert.public_bytes(serialization.Encoding.PEM)
        )

        (path / (name + ".key")).write_bytes(
            _key_pem(key)
        )

    server = build_witness_server(
        str(path / "witness.sqlite3"),
        "127.0.0.1",
        0,
        str(path / "server.pem"),
        str(path / "server.key"),
        str(path / "ca.pem"),
        expected_m1_client_cn="thronos-m1-evidence-monitor",
        expected_m1_client_sha256=_hash(
            client_cert.public_bytes(
                serialization.Encoding.DER
            )
        ),
        m1_root_public_key_b64=root_b64,
        m1_root_fingerprint=root_pin,
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )

    thread.start()

    try:
        port = server.server_address[1]

        client = M1HttpsWitnessClient(
            f"https://127.0.0.1:{port}",
            ca_file=path / "ca.pem",
            ca_sha256=_hash(
                (path / "ca.pem").read_bytes()
            ),
            server_cert_sha256=_hash(
                server_cert.public_bytes(
                    serialization.Encoding.DER
                )
            ),
            client_cert=path / "client.pem",
            client_key=path / "client.key",
        )

        def post(endpoint, payload, *,
                 identity="client",
                 tls_version=ssl.TLSVersion.TLSv1_3):

            context = ssl.create_default_context(
                cafile=str(path / "ca.pem")
            )

            context.minimum_version = tls_version
            context.maximum_version = tls_version

            context.load_cert_chain(
                str(path / (identity + ".pem")),
                str(path / (identity + ".key")),
            )

            connection = http.client.HTTPSConnection(
                "127.0.0.1",
                port,
                context=context,
                timeout=5,
            )

            try:
                connection.request(
                    "POST",
                    endpoint,
                    body=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                    },
                )

                response = connection.getresponse()

                return (
                    response.status,
                    json.loads(response.read()),
                )

            finally:
                connection.close()

        endpoint = "/m1/v2/circuit-breaker"

        def request(expected, target):
            return {
                "expected": expected,
                "target": target,
                "signed_manifest": manifest,
            }

        def reject(expected, target, payload, **kwargs):

            baseline = client.read_m1_circuit_breaker()

            status, body = post(
                endpoint,
                payload,
                **kwargs,
            )

            assert status in {400, 403, 409}
            assert body.get("ok") is False
            assert body.get("breaker_verified") is not True

            assert (
                client.read_m1_circuit_breaker()
                == baseline
            )

            return status

        rotated_records = [
            records[0],
            replace(records[1], status="revoked"),
            records[2],
        ]

        manifest2, registry2 = make_registry_manifest(
            rig["records"],
            root,
            governance_keys=rotated_records,
            revision=2,
            previous=registry.manifest_digest,
        )

        registry_target2 = {
            "revision": registry2.revision,
            "digest": registry2.manifest_digest,
            "root_fingerprint": registry2.root_fingerprint,
            "previous_digest": registry2.previous_digest,
        }

        def reject_rotation(expected, target, signed_manifest):
            before_registry = client.read_m1_registry_state()
            before_breaker = client.read_m1_circuit_breaker()

            status, response = post(
                endpoint,
                {
                    "expected": expected,
                    "target": target,
                    "signed_manifest": signed_manifest,
                },
            )

            assert status in {400, 403, 409}
            assert response.get("ok") is False
            assert response.get("breaker_verified") is not True

            assert (
                client.read_m1_registry_state()
                == before_registry
            )

            assert (
                client.read_m1_circuit_breaker()
                == before_breaker
            )

        with patch("time.time", return_value=NOW):

            # 1. Initialize signed registry revision 1.

            assert client.compare_and_set_m1_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
            ) is True

            assert client.read_m1_registry_state() == registry_target

            print("PASS 1: SIGNED REGISTRY V1 VIA MTLS")

            # 2. Original A+B quorum.

            first = make_target(1, ZERO_DIGEST)

            assert client.compare_and_set_m1_signed_circuit_breaker(
                None,
                first,
                signed_manifest=manifest,
            ) is True

            assert client.read_m1_circuit_breaker() == first

            print("PASS 2: ORIGINAL GOVERNANCE QUORUM")

            # 3. Revoke B and enroll C.

            assert client.compare_and_set_m1_signed_registry(
                registry_target,
                registry_target2,
                signed_manifest=manifest2,
            ) is True

            assert (
                client.read_m1_registry_state()
                == registry_target2
            )

            print("PASS 3: SIGNED REGISTRY V2 VIA MTLS")

            # 4. Old registry manifest rejected.

            reject_rotation(first, first, manifest)

            print("PASS 4: OLD REGISTRY HTTP REJECTED")

            # 5. Historical A+B replay under current registry.

            reject_rotation(first, first, manifest2)

            print("PASS 5: REVOKED HISTORICAL REPLAY REJECTED")

            # 6. Fresh CLOSED signed by A+B.

            invalid_closed = make_target(
                2, first["digest"], signers=(0, 1)
            )

            reject_rotation(
                first,
                invalid_closed,
                manifest2,
            )

            print("PASS 6: REVOKED CLOSED SIGNER REJECTED")

            # 7. OPEN signed by revoked B.

            invalid_open = make_target(
                2,
                first["digest"],
                state="open",
                signers=(1,),
            )

            reject_rotation(
                first,
                invalid_open,
                manifest2,
            )

            print("PASS 7: REVOKED OPEN SIGNER REJECTED")

            # 8. CLOSED with insufficient active quorum.

            insufficient = make_target(
                2, first["digest"], signers=(0,)
            )

            reject_rotation(
                first,
                insufficient,
                manifest2,
            )

            print("PASS 8: INSUFFICIENT QUORUM REJECTED")

            # 9. Active A can OPEN.

            second = make_target(
                2,
                first["digest"],
                state="open",
                signers=(0,),
            )

            assert client.compare_and_set_m1_signed_circuit_breaker(
                first,
                second,
                signed_manifest=manifest2,
            ) is True

            assert client.read_m1_circuit_breaker() == second

            print("PASS 9: ACTIVE SIGNER OPEN VIA MTLS")

            # 10. Rotated A+C quorum can CLOSE.

            third = make_target(
                3, second["digest"], signers=(0, 2)
            )

            assert client.compare_and_set_m1_signed_circuit_breaker(
                second,
                third,
                signed_manifest=manifest2,
            ) is True

            assert client.read_m1_circuit_breaker() == third

            print("PASS 10: ROTATED QUORUM CLOSED VIA MTLS")

            # 11. Registry downgrade through raw HTTPS.

            status, response = post(
                "/m1/v2/registry",
                {
                    "expected": registry_target2,
                    "target": registry_target,
                    "signed_manifest": manifest,
                },
            )

            assert status in {400, 403, 409}
            assert response.get("ok") is False
            assert response.get("manifest_verified") is not True

            assert (
                client.read_m1_registry_state()
                == registry_target2
            )

            assert client.read_m1_circuit_breaker() == third

            print("PASS 11: HTTP REGISTRY DOWNGRADE REJECTED")

            # 12. New independent HTTPS client.

            restarted_client = M1HttpsWitnessClient(
                f"https://127.0.0.1:{port}",
                ca_file=path / "ca.pem",
                ca_sha256=_hash(
                    (path / "ca.pem").read_bytes()
                ),
                server_cert_sha256=_hash(
                    server_cert.public_bytes(
                        serialization.Encoding.DER
                    )
                ),
                client_cert=path / "client.pem",
                client_key=path / "client.key",
            )

            assert (
                restarted_client.read_m1_registry_state()
                == registry_target2
            )

            assert (
                restarted_client.read_m1_circuit_breaker()
                == third
            )

            print("PASS 12: ROTATED STATE VIA NEW CLIENT")

            # 13. Verified replay under current governance.

            assert restarted_client.compare_and_set_m1_signed_circuit_breaker(
                third,
                third,
                signed_manifest=manifest2,
            ) is True

            assert (
                restarted_client.read_m1_circuit_breaker()
                == third
            )

            print("PASS 13: CURRENT GOVERNANCE REPLAY VERIFIED")

            # 14. Reject revoked signer after valid advancement.

            revoked = make_target(
                4, third["digest"], signers=(0, 1)
            )

            reject_rotation(
                third,
                revoked,
                manifest2,
            )

            print("PASS 14: REVOKED SIGNER REMAINS BLOCKED")

            # 15. Final remote state must be unchanged.

            assert (
                restarted_client.read_m1_registry_state()
                == registry_target2
            )

            assert (
                restarted_client.read_m1_circuit_breaker()
                == third
            )

            assert restarted_client.source_ids() == ()

            print("PASS 15: FINAL REMOTE STATE VERIFIED")

    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not thread.is_alive()

    (path / "witness.sqlite3").unlink()

    assert not (path / "witness.sqlite3").exists()

    print("PASS 16: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 09C.2 MTLS ROTATION ACCEPTANCE: 16/16 PASS")



def test_m1_s2_coordinator_governance_rotation(rig, tmp_path):
    import threading
    from unittest.mock import patch
    from cryptography.hazmat.primitives.asymmetric import rsa

    from test_m1_s1_witness import _cert, _key_pem, _hash

    from services.m1_s1_witness import (
        M1HttpsWitnessClient,
        M1WitnessError,
    )

    from thronos_regtest_settlement.witness import (
        build_witness_server,
    )

    path = tmp_path / "mtls-coordinator-rotation"
    path.mkdir()

    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    ca_cert = _cert(
        "THRONOS coordinator rotation test CA",
        ca_key.public_key(),
        None,
        ca_key,
        ca=True,
    )

    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    server_cert = _cert(
        "localhost",
        server_key.public_key(),
        ca_cert,
        ca_key,
        server=True,
    )

    client_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    client_cert = _cert(
        "thronos-m1-evidence-monitor",
        client_key.public_key(),
        ca_cert,
        ca_key,
    )

    paths = {
        "ca": path / "ca.pem",
        "server_cert": path / "server.pem",
        "server_key": path / "server.key",
        "client_cert": path / "client.pem",
        "client_key": path / "client.key",
    }

    paths["ca"].write_bytes(
        ca_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_cert"].write_bytes(
        server_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["server_key"].write_bytes(
        _key_pem(server_key)
    )

    paths["client_cert"].write_bytes(
        client_cert.public_bytes(serialization.Encoding.PEM)
    )

    paths["client_key"].write_bytes(
        _key_pem(client_key)
    )

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    server = build_witness_server(
        str(path / "witness.sqlite3"),
        "127.0.0.1",
        0,
        str(paths["server_cert"]),
        str(paths["server_key"]),
        str(paths["ca"]),
        expected_m1_client_cn="thronos-m1-evidence-monitor",
        expected_m1_client_sha256=_hash(
            client_cert.public_bytes(serialization.Encoding.DER)
        ),
        m1_root_public_key_b64=root_b64,
        m1_root_fingerprint=root_pin,
    )

    thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
    )

    thread.start()

    try:
        config = {
            "base_url": (
                f"https://127.0.0.1:{server.server_address[1]}"
            ),
            "ca_file": paths["ca"],
            "ca_sha256": _hash(paths["ca"].read_bytes()),
            "server_cert_sha256": _hash(
                server_cert.public_bytes(
                    serialization.Encoding.DER
                )
            ),
            "client_cert": paths["client_cert"],
            "client_key": paths["client_key"],
        }

        client = M1HttpsWitnessClient(**config)

        registry = rig["monitor"].trust_registry

        monitor = SettlementIntentMonitor(
            policy=rig["policy"],
            trust_registry=registry,
            store=rig["store"],
            witness=client,
        )

        envelopes = make_envelopes(rig)
        old_breaker = make_breaker(rig)

        new_governance_key = Ed25519PrivateKey.generate()

        governance_private = [
            *rig["governance_private"],
            new_governance_key,
        ]

        governance_records = make_governance_records(
            governance_private
        )

        rotated_records = [
            governance_records[0],
            replace(governance_records[1], status="revoked"),
            governance_records[2],
        ]

        manifest2, registry2 = make_registry_manifest(
            rig["records"],
            rig["root_key"],
            governance_keys=rotated_records,
            revision=2,
            previous=registry.manifest_digest,
        )

        registry_target2 = {
            "revision": registry2.revision,
            "digest": registry2.manifest_digest,
            "root_fingerprint": registry2.root_fingerprint,
            "previous_digest": registry2.previous_digest,
        }

        with patch("time.time", return_value=NOW):

            # 1. Establish a valid baseline proposal.

            first = monitor.propose(
                rig["candidate"],
                envelopes,
                circuit_breaker=old_breaker,
                now=NOW,
            )

            assert first.payload["proposal_state"] == "proposed_only"

            print("PASS 1: BASELINE PROPOSAL CREATED")

            remote_registry1 = client.read_m1_registry_state()
            remote_breaker1 = client.read_m1_circuit_breaker()

            assert remote_registry1["revision"] == 1
            assert remote_breaker1["version"] == 1

            print("PASS 2: BASELINE CONTROL STATE VERIFIED")

            checkpoints = {
                source_id: client.read_checkpoint(source_id)
                for source_id in client.source_ids()
            }

            assert len(checkpoints) == 2

            baseline_proposal = (
                rig["store"].latest_m1_settlement_proposal()
            )

            baseline_cursors = {
                source_id: rig["store"].m1_evidence_cursor(source_id)
                for source_id in checkpoints
            }

            # 3. Rotate registry independently at Witness.

            assert client.compare_and_set_m1_signed_registry(
                remote_registry1,
                registry_target2,
                signed_manifest=manifest2,
            ) is True

            assert (
                client.read_m1_registry_state()
                == registry_target2
            )

            print("PASS 3: INDEPENDENT REGISTRY ROTATION")

            # Old CLOSED remains stored, but must not authorize
            # any new proposal under revoked governance.

            assert (
                client.read_m1_circuit_breaker()
                == remote_breaker1
            )

            print("PASS 4: HISTORICAL BREAKER RETAINED")

            next_snapshot = _snapshot()

            next_snapshot["chain"] = {
                "tip_height": 138,
                "tip_hash": "e" * 64,
                "anchor_height": 137,
                "anchor_hash": TIP,
            }

            next_snapshot["outpoint"]["confirmations"] = 7

            next_snapshot["reserve"]["observed_tip_hash"] = (
                "e" * 64
            )

            next_snapshot["accounting"]["observed_tip_hash"] = (
                "e" * 64
            )

            next_envelopes = make_envelopes(
                rig,
                snapshot=next_snapshot,
                sequence=2,
                previous_by_source={
                    item.source_id: item.digest
                    for item in envelopes
                },
            )

            def assert_no_advancement():

                assert (
                    rig["store"].latest_m1_settlement_proposal()
                    == baseline_proposal
                )

                assert (
                    client.read_m1_registry_state()
                    == registry_target2
                )

                assert (
                    client.read_m1_circuit_breaker()
                    == remote_breaker1
                )

                assert set(client.source_ids()) == set(checkpoints)

                for source_id, checkpoint in checkpoints.items():

                    assert (
                        client.read_checkpoint(source_id)
                        == checkpoint
                    )

                    assert (
                        rig["store"].m1_evidence_cursor(source_id)
                        == baseline_cursors[source_id]
                    )

            # 5. Stale coordinator still trusts registry V1.

            with pytest.raises(
                M1Error,
                match="EVIDENCE_TRUST_REGISTRY_ROLLBACK_OR_CONFLICT",
            ):
                monitor.propose(
                    rig["candidate"],
                    next_envelopes,
                    circuit_breaker=old_breaker,
                    now=NOW,
                )

            print("PASS 5: STALE COORDINATOR REJECTED")

            assert_no_advancement()

            print("PASS 6: STALE COORDINATOR NO ADVANCEMENT")

            # 7. Updated coordinator receives registry V2.

            updated_monitor = SettlementIntentMonitor(
                policy=rig["policy"],
                trust_registry=registry2,
                store=rig["store"],
                witness=client,
            )

            with pytest.raises(
                M1Error,
                match="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            ):
                updated_monitor.propose(
                    rig["candidate"],
                    next_envelopes,
                    circuit_breaker=old_breaker,
                    now=NOW,
                )

            print("PASS 7: REVOKED HISTORICAL BREAKER REJECTED")

            assert_no_advancement()

            print("PASS 8: REVOKED BREAKER NO ADVANCEMENT")

            # 9. Generate a fresh CLOSED breaker at version 2.

            unsigned = CircuitBreakerState(
                "closed",
                2,
                NOW,
                NOW + 90,
                old_breaker.digest,
                "M1-S2 coordinator governance rotation",
                (),
            )

            def sign_breaker(signers):

                signatures = tuple({
                    "key_id": governance_records[i].key_id,
                    "signature_b64": base64.b64encode(
                        governance_private[i].sign(
                            unsigned.signing_bytes()
                        )
                    ).decode("ascii"),
                } for i in signers)

                return replace(
                    unsigned,
                    signatures=signatures,
                )

            revoked_breaker = sign_breaker((0, 1))

            with pytest.raises(
                M1Error,
                match="CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING",
            ):
                updated_monitor.propose(
                    rig["candidate"],
                    next_envelopes,
                    circuit_breaker=revoked_breaker,
                    now=NOW,
                )

            print("PASS 9: FRESH REVOKED SIGNATURE REJECTED")

            insufficient = sign_breaker((0,))

            with pytest.raises(
                M1Error,
                match="CIRCUIT_BREAKER_APPROVALS_INSUFFICIENT",
            ):
                updated_monitor.propose(
                    rig["candidate"],
                    next_envelopes,
                    circuit_breaker=insufficient,
                    now=NOW,
                )

            print("PASS 10: INSUFFICIENT ACTIVE QUORUM REJECTED")

            assert_no_advancement()

            print("PASS 11: ALL REJECTIONS PRESERVE STATE")

            # 12. Valid signatures A+C restore proposal capability.

            fresh_breaker = sign_breaker((0, 2))

            second = updated_monitor.propose(
                rig["candidate"],
                next_envelopes,
                circuit_breaker=fresh_breaker,
                now=NOW,
            )

            assert second.proposal_hash != first.proposal_hash

            print("PASS 12: ROTATED QUORUM PROPOSAL ACCEPTED")

            assert second.payload["trust_registry_revision"] == 2

            assert (
                second.payload["trust_registry_digest"]
                == registry2.manifest_digest
            )

            assert second.payload["circuit_breaker_version"] == 2

            assert (
                second.payload["circuit_breaker_digest"]
                == fresh_breaker.digest
            )

            print("PASS 13: EXACT ROTATED CONTROL BINDING")

            local_registry = rig["store"].m1_control_state(
                "evidence_registry"
            )

            local_breaker = rig["store"].m1_control_state(
                "circuit_breaker"
            )

            assert local_registry["witness_acked"] is True
            assert local_registry["version"] == 2

            assert local_breaker["witness_acked"] is True
            assert local_breaker["version"] == 2

            assert (
                client.read_m1_registry_state()
                == registry_target2
            )

            remote_breaker2 = client.read_m1_circuit_breaker()

            assert remote_breaker2["version"] == 2
            assert remote_breaker2["digest"] == fresh_breaker.digest

            print("PASS 14: CONTROL HIGH WATER SYNCHRONIZED")

            for source_id in checkpoints:

                checkpoint = client.read_checkpoint(source_id)

                assert checkpoint.sequence == 2
                assert checkpoint.proposal_hash == second.proposal_hash

            print("PASS 15: EVIDENCE ADVANCED EXACTLY ONCE")

            assert updated_monitor.load_proposal(
                first.proposal_hash
            ) == first

            assert updated_monitor.load_proposal(
                second.proposal_hash
            ) == second

            print("PASS 16: BOTH PROPOSALS DURABLE")

            for proposal in (first, second):

                assert (
                    proposal.payload["proposal_state"]
                    == "proposed_only"
                )

                assert proposal.payload["authorization_grant"] is None
                assert proposal.payload["reservation"] is None
                assert proposal.payload["execution"] is None

            print("PASS 17: PROPOSALS REMAIN NON-EXECUTABLE")

    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert not thread.is_alive()

    (path / "witness.sqlite3").unlink()

    assert not (path / "witness.sqlite3").exists()

    print("PASS 18: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 09D.2 COORDINATOR ROTATION ACCEPTANCE: 18/18 PASS")



def test_m1_s2_evidence_commit_independent_controls(rig, tmp_path):
    from copy import deepcopy
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    root = Ed25519PrivateKey.generate()

    governance = [
        Ed25519PrivateKey.generate(),
        Ed25519PrivateKey.generate(),
    ]

    records = make_governance_records(governance)

    manifest, registry = make_registry_manifest(
        rig["records"],
        root,
        governance_keys=records,
    )

    root_public = root.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(
        root_public
    ).decode("ascii")

    root_pin = hashlib.sha256(
        root_public
    ).hexdigest()

    def registry_target(reg):
        return {
            "revision": reg.revision,
            "digest": reg.manifest_digest,
            "root_fingerprint": reg.root_fingerprint,
            "previous_digest": reg.previous_digest,
        }

    def make_signed_breaker(
        version=1,
        previous=ZERO_DIGEST,
        state="closed",
        signers=(0, 1),
    ):
        breaker = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=NOW,
            expires_at=NOW + 90,
            previous_digest=previous,
            reason="M1-S2 evidence commit acceptance",
        )

        signatures = tuple(
            {
                "key_id": records[i].key_id,
                "signature_b64": base64.b64encode(
                    governance[i].sign(
                        breaker.signing_bytes()
                    )
                ).decode("ascii"),
            }
            for i in signers
        )

        return replace(
            breaker,
            signatures=signatures,
        )

    breaker = make_signed_breaker()

    target_registry = registry_target(registry)

    target_breaker = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    payload = {
        "trust_registry_revision": registry.revision,
        "trust_registry_digest": registry.manifest_digest,
        "trust_root_fingerprint": registry.root_fingerprint,
        "circuit_breaker_version": breaker.version,
        "circuit_breaker_digest": breaker.digest,
    }

    path = tmp_path / "commit-controls.sqlite3"

    store = SQLiteWitness(str(path))

    def verify(**overrides):
        config = {
            "proposal_payload": payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            "root_public_key_b64": root_b64,
            "pinned_root_fingerprint": root_pin,
        }

        config.update(overrides)

        return store._m1_verify_evidence_commit_controls_locked(
            **config
        )

    def snapshot():
        return (
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
            store.m1_read_checkpoints(),
            store.db.execute(
                "SELECT COUNT(*) "
                "FROM m1_evidence_commit_receipts"
            ).fetchone()[0],
        )

    def reject(**overrides):
        before = snapshot()

        with store.lock:
            store.db.execute("BEGIN IMMEDIATE")

            try:
                with pytest.raises(ContractError):
                    verify(**overrides)

                assert store.db.in_transaction
                assert snapshot() == before

            finally:
                if store.db.in_transaction:
                    store.db.execute("ROLLBACK")

        assert snapshot() == before
        assert not store.db.in_transaction

    try:
        with patch("time.time", return_value=NOW):

            # TEST 1: Transaction required.

            with pytest.raises(ContractError):
                verify()

            print("PASS 1: TRANSACTION REQUIRED")

            # TEST 2: Missing registry.

            reject()

            print("PASS 2: MISSING REGISTRY REJECTED")

            # TEST 3: Signed registry initialization.

            assert store.m1_compare_and_set_signed_registry(
                None,
                target_registry,
                signed_manifest=manifest,
                root_public_key_b64=root_b64,
                pinned_root_fingerprint=root_pin,
            ) is True

            print("PASS 3: SIGNED REGISTRY INITIALIZED")

            # TEST 4: Missing breaker.

            reject()

            print("PASS 4: MISSING BREAKER REJECTED")

            # TEST 5: Signed CLOSED breaker initialization.

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                target_breaker,
                signed_manifest=manifest,
                root_public_key_b64=root_b64,
                pinned_root_fingerprint=root_pin,
            ) is True

            print("PASS 5: SIGNED BREAKER INITIALIZED")

            # TEST 6: Valid independent controls.

            before = snapshot()

            with store.lock:
                store.db.execute("BEGIN IMMEDIATE")

                try:
                    verified_registry, verified_breaker = verify()

                    assert (
                        verified_registry.manifest_digest
                        == registry.manifest_digest
                    )

                    assert (
                        verified_breaker.digest
                        == breaker.digest
                    )

                    assert verified_breaker.state == "closed"
                    assert store.db.in_transaction

                    assert snapshot() == before

                finally:
                    store.db.execute("ROLLBACK")

            print("PASS 6: VALID SIGNED CONTROLS VERIFIED")

            # TEST 7: Incorrect independent root pin.

            reject(
                pinned_root_fingerprint=ZERO_DIGEST
            )

            print("PASS 7: WRONG ROOT PIN REJECTED")

            # TEST 8: Forged root signature.

            forged_manifest = deepcopy(manifest)

            forged_manifest["signature_b64"] = (
                base64.b64encode(bytes(64))
                .decode("ascii")
            )

            reject(signed_manifest=forged_manifest)

            print("PASS 8: FORGED ROOT SIGNATURE REJECTED")

            # TEST 9: Forged governance signature.

            forged_breaker = deepcopy(
                breaker.as_record()
            )

            forged_breaker["signatures"][0][
                "signature_b64"
            ] = base64.b64encode(
                bytes(64)
            ).decode("ascii")

            reject(signed_breaker=forged_breaker)

            print("PASS 9: FORGED GOVERNANCE SIGNATURE REJECTED")

            # TEST 10: Insufficient quorum.

            insufficient = make_signed_breaker(
                signers=(0,)
            )

            reject(
                signed_breaker=insufficient.as_record()
            )

            print("PASS 10: INSUFFICIENT QUORUM REJECTED")

            # TEST 11: Duplicate signer.

            duplicate = make_signed_breaker(
                signers=(0, 0)
            )

            reject(
                signed_breaker=duplicate.as_record()
            )

            print("PASS 11: DUPLICATE SIGNER REJECTED")

            # TEST 12: Every proposal control field bound.

            for field in payload:

                bad = deepcopy(payload)

                if type(bad[field]) is int:
                    bad[field] += 1
                else:
                    bad[field] = ZERO_DIGEST

                reject(proposal_payload=bad)

            print("PASS 12: ALL PROPOSAL CONTROL FIELDS BOUND")

            # TEST 13: Expired breaker.

            with patch(
                "time.time",
                return_value=NOW + 91,
            ):
                reject()

            print("PASS 13: EXPIRED BREAKER REJECTED")

            # TEST 14: Expired registry.

            with patch(
                "time.time",
                return_value=registry.expires_at,
            ):
                reject()

            print("PASS 14: EXPIRED REGISTRY REJECTED")

            # TEST 15: Signed OPEN breaker rejected.

            opened = make_signed_breaker(
                version=2,
                previous=breaker.digest,
                state="open",
                signers=(0,),
            )

            reject(signed_breaker=opened.as_record())

            print("PASS 15: SIGNED OPEN BREAKER REJECTED")

            # TEST 16: Current breaker advanced to OPEN.

            opened_target = {
                "version": opened.version,
                "digest": opened.digest,
                "payload": opened.as_record(),
            }

            assert store.m1_compare_and_set_signed_circuit_breaker(
                target_breaker,
                opened_target,
                signed_manifest=manifest,
                root_public_key_b64=root_b64,
                pinned_root_fingerprint=root_pin,
            ) is True

            reject()

            print("PASS 16: STALE CLOSED BREAKER REJECTED")

            # TEST 17: Registry rotation revokes a signer.

            rotated_records = [
                records[0],
                replace(
                    records[1],
                    status="revoked",
                ),
            ]

            rotated_manifest, rotated_registry = (
                make_registry_manifest(
                    rig["records"],
                    root,
                    governance_keys=rotated_records,
                    revision=2,
                    previous=registry.manifest_digest,
                )
            )

            rotated_target = registry_target(
                rotated_registry
            )

            assert store.m1_compare_and_set_signed_registry(
                target_registry,
                rotated_target,
                signed_manifest=rotated_manifest,
                root_public_key_b64=root_b64,
                pinned_root_fingerprint=root_pin,
            ) is True

            reject()

            print("PASS 17: OLD REGISTRY REJECTED AFTER ROTATION")

            # TEST 18: Revoked signer rejected independently.

            rotated_payload = deepcopy(payload)

            rotated_payload.update({
                "trust_registry_revision":
                    rotated_registry.revision,
                "trust_registry_digest":
                    rotated_registry.manifest_digest,
                "trust_root_fingerprint":
                    rotated_registry.root_fingerprint,
            })

            with store.lock:
                store.db.execute("BEGIN IMMEDIATE")

                try:
                    with pytest.raises(ContractError) as err:
                        verify(
                            proposal_payload=rotated_payload,
                            signed_manifest=rotated_manifest,
                        )

                    assert (
                        "independent breaker verification failed"
                        in str(err.value)
                    )

                    assert store.db.in_transaction

                finally:
                    store.db.execute("ROLLBACK")

            print("PASS 18: REVOKED GOVERNANCE SIGNER REJECTED")

            # TEST 19: Validator never advances evidence.

            assert store.m1_read_checkpoints() == {}

            assert store.db.execute(
                "SELECT COUNT(*) "
                "FROM m1_evidence_commit_receipts"
            ).fetchone()[0] == 0

            print("PASS 19: NO EVIDENCE OR RECEIPT ADVANCEMENT")

            # TEST 20: Exact durable control state.

            assert (
                store.m1_read_registry_state()
                == rotated_target
            )

            assert (
                store.m1_read_circuit_breaker()
                == opened_target
            )

            store.db.close()
            store = SQLiteWitness(str(path))

            assert (
                store.m1_read_registry_state()
                == rotated_target
            )

            assert (
                store.m1_read_circuit_breaker()
                == opened_target
            )

            reject()

            print("PASS 20: CONTROL REJECTION SURVIVES REOPEN")

            # TEST 21: Database integrity.

            assert not store.db.in_transaction

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            print("PASS 21: SQLITE INTEGRITY VERIFIED")

    finally:
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")

        store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 22: WITNESS SQLITE HANDLE RELEASED")
    print("PATCH 10D.5 CRYPTOGRAPHIC ACCEPTANCE: 22/22 PASS")


def test_m1_s2_real_coordinator_commit_binding(rig, tmp_path):
    from copy import deepcopy
    from dataclasses import asdict
    from unittest.mock import patch

    from services.settlement_intent_m1 import (
        PROPOSAL_DOMAIN,
        _canonical,
        _sha256,
    )

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()

    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(
        root_public
    ).decode("ascii")

    root_pin = hashlib.sha256(
        root_public
    ).hexdigest()

    with patch("time.time", return_value=NOW):

        # TEST 1: Real Coordinator proposal.

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        payload = proposal.payload

        assert payload["proposal_state"] == "proposed_only"

        print("PASS 1: REAL COORDINATOR PROPOSAL CREATED")

        # TEST 2: Existing proposal schema.

        validate(
            payload,
            json.loads(
                Path(
                    "schemas/settlement-intent-proposal-m1.schema.json"
                ).read_text(encoding="utf-8")
            ),
        )

        print("PASS 2: EXISTING PROPOSAL SCHEMA VERIFIED")

        # TEST 3: Existing canonical proposal hash.

        assert proposal.proposal_hash == _sha256(
            PROPOSAL_DOMAIN + _canonical(payload)
        )

        print("PASS 3: REAL PROPOSAL HASH VERIFIED")

        # TEST 4: Evidence bundle matches signed envelopes.

        assert payload["evidence_bundle_hash"] == _sha256(
            _canonical(sorted(
                (envelope.source_id, envelope.digest)
                for envelope in envelopes
            ))
        )

        print("PASS 4: SIGNED EVIDENCE BUNDLE BOUND")

        # TEST 5: Use existing Coordinator conversion methods.

        records = payload["source_checkpoints"]

        expected = {}
        target = {}

        for record in records:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        assert len(target) == 2

        assert set(target) == set(
            payload["evidence_sources"]
        )

        print("PASS 5: REAL CHECKPOINT CONTRACT VERIFIED")

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
        }

        path = tmp_path / "coordinator-binding.sqlite3"

        store = SQLiteWitness(str(path))

        try:

            # TEST 6: New validator accepts real payload.

            digest = (
                store._m1_validate_evidence_commit_binding(
                    **request
                )
            )

            assert store._m1_hash(digest)

            print("PASS 6: REAL COORDINATOR BINDING ACCEPTED")

            # TEST 7: Exact domain-separated request digest.

            assert digest == _sha256(
                b"thronos/m1/evidence-commit-request/v2\n"
                + _canonical(request)
            )

            print("PASS 7: EXACT REQUEST DIGEST VERIFIED")

            # TEST 8: Independent signed registry.

            registry_target = {
                "revision": registry.revision,
                "digest": registry.manifest_digest,
                "root_fingerprint": registry.root_fingerprint,
                "previous_digest": registry.previous_digest,
            }

            root_config = {
                "root_public_key_b64": root_b64,
                "pinned_root_fingerprint": root_pin,
            }

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 8: REAL SIGNED REGISTRY VERIFIED")

            # TEST 9: Independent signed breaker.

            breaker_target = {
                "version": breaker.version,
                "digest": breaker.digest,
                "payload": breaker.as_record(),
            }

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 9: REAL SIGNED BREAKER VERIFIED")

            # TEST 10: Both validators accept the same request.

            with store.lock:
                store.db.execute("BEGIN IMMEDIATE")

                try:
                    verified_registry, verified_breaker = (
                        store._m1_verify_evidence_commit_controls_locked(
                            proposal_payload=payload,
                            signed_manifest=manifest,
                            signed_breaker=breaker.as_record(),
                            **root_config,
                        )
                    )

                    assert (
                        verified_registry.manifest_digest
                        == payload["trust_registry_digest"]
                    )

                    assert (
                        verified_breaker.digest
                        == payload["circuit_breaker_digest"]
                    )

                    assert store.db.in_transaction

                finally:
                    store.db.execute("ROLLBACK")

            print("PASS 10: BOTH VALIDATORS ACCEPT REAL PROPOSAL")

            # TEST 11: Tampered checkpoint rejected.

            bad = deepcopy(request)

            sid = next(iter(bad["target"]))

            bad["target"][sid]["evidence_digest"] = (
                "f" * 64
            )

            with pytest.raises(ContractError):
                store._m1_validate_evidence_commit_binding(
                    **bad
                )

            print("PASS 11: CHECKPOINT SUBSTITUTION REJECTED")

            # TEST 12: Validators have not advanced evidence.

            assert store.m1_read_checkpoints() == {}

            assert store.db.execute(
                "SELECT COUNT(*) "
                "FROM m1_evidence_commit_receipts"
            ).fetchone()[0] == 0

            print("PASS 12: NO EVIDENCE OR RECEIPT ADVANCEMENT")

            # TEST 13: Proposal remains non-executable.

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):
                assert payload[field] is None

            assert monitor.load_proposal(
                proposal.proposal_hash
            ) == proposal

            print("PASS 13: PROPOSAL ONLY INVARIANTS PRESERVED")

            # TEST 14: SQLite integrity.

            assert not store.db.in_transaction

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            print("PASS 14: SQLITE INTEGRITY VERIFIED")

        finally:
            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        path.unlink()

        assert not path.exists()

        print("PASS 15: WITNESS SQLITE HANDLE RELEASED")

    print("PATCH 10D.6 COORDINATOR COMPATIBILITY: 15/15 PASS")


def test_m1_s2_atomic_control_bound_evidence_commit(rig, tmp_path):
    from copy import deepcopy
    from dataclasses import asdict
    from unittest.mock import patch

    from services.settlement_intent_m1 import (
        _canonical,
        _sha256,
    )

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    paths = []

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        payload = proposal.payload

        expected = {}
        target = {}

        for record in payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
        }

        def commit(store, **overrides):

            args = {
                **request,
                **root_config,
            }

            args.update(overrides)

            return store.m1_commit_control_bound_evidence_batch(
                **args
            )

        def receipt_count(store):

            return store.db.execute(
                "SELECT COUNT(*) "
                "FROM m1_evidence_commit_receipts"
            ).fetchone()[0]

        def initialize(store):

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

        def new_store(filename):

            path = tmp_path / filename

            paths.append(path)

            return SQLiteWitness(str(path))

        def close(store):

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        def assert_empty(store):

            assert store.m1_read_checkpoints() == {}
            assert receipt_count(store) == 0
            assert not store.db.in_transaction

        def assert_integrity(store):

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

        # TESTS 1-3: Missing controls fail closed.

        store = new_store("atomic-main.sqlite3")

        try:

            with pytest.raises(ContractError):
                commit(store)

            assert_empty(store)

            print("PASS 1: MISSING REGISTRY REJECTED")

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            with pytest.raises(ContractError):
                commit(store)

            assert_empty(store)

            print("PASS 2: MISSING BREAKER REJECTED")

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 3: SIGNED CONTROLS INITIALIZED")

            # TEST 4: Wrong independent root.

            with pytest.raises(ContractError):
                commit(
                    store,
                    pinned_root_fingerprint=ZERO_DIGEST,
                )

            assert_empty(store)

            print("PASS 4: WRONG ROOT PIN REJECTED")

            # TEST 5: Tampered target.

            bad_target = deepcopy(target)

            sid = next(iter(bad_target))

            bad_target[sid]["evidence_digest"] = "f" * 64

            with pytest.raises(ContractError):
                commit(store, target=bad_target)

            assert_empty(store)

            print("PASS 5: TAMPERED TARGET REJECTED")

            # TEST 6: Forged governance signature.

            forged = deepcopy(breaker.as_record())

            forged["signatures"][0]["signature_b64"] = (
                base64.b64encode(bytes(64)).decode("ascii")
            )

            with pytest.raises(ContractError):
                commit(store, signed_breaker=forged)

            assert_empty(store)

            print("PASS 6: FORGED GOVERNANCE SIGNATURE REJECTED")

            # TEST 7: Reject an already open caller transaction.

            with store.lock:

                store.db.execute("BEGIN IMMEDIATE")

                try:

                    with pytest.raises(ContractError):
                        commit(store)

                    assert store.db.in_transaction

                finally:

                    store.db.execute("ROLLBACK")

            assert_empty(store)

            print("PASS 7: EXISTING TRANSACTION REJECTED")

            # TEST 8: Real atomic commit.

            receipt = commit(store)

            assert store.m1_read_checkpoints() == target
            assert receipt_count(store) == 1
            assert not store.db.in_transaction

            print("PASS 8: ATOMIC EVIDENCE AND RECEIPT COMMIT")

            # TEST 9: Exact receipt contents.

            reference_digest = _sha256(
                b"thronos/m1/evidence-commit-request/v2" + bytes([10])
                + _canonical(request)
            )

            assert receipt == {
                "proposal_hash": proposal.proposal_hash,
                "request_digest": reference_digest,
                "registry_revision": registry.revision,
                "registry_digest": registry.manifest_digest,
                "root_fingerprint": registry.root_fingerprint,
                "breaker_version": breaker.version,
                "breaker_digest": breaker.digest,
                "committed_at": NOW,
            }

            print("PASS 9: EXACT RECEIPT BINDING VERIFIED")

            # TEST 10: Database receipt matches response.

            row = store.db.execute(
                "SELECT receipt_json FROM "
                "m1_evidence_commit_receipts "
                "WHERE proposal_hash=?",
                (proposal.proposal_hash,),
            ).fetchone()

            assert json.loads(row[0]) == receipt

            print("PASS 10: DURABLE RECEIPT CONTENT VERIFIED")

            # TEST 11: Exact replay.

            assert commit(store) == receipt

            assert receipt_count(store) == 1
            assert store.m1_read_checkpoints() == target

            print("PASS 11: EXACT HISTORICAL REPLAY VERIFIED")

            # TEST 12: Same proposal, different request.

            with pytest.raises(ContractError):
                commit(store, signed_breaker=forged)

            assert receipt_count(store) == 1
            assert store.m1_read_checkpoints() == target

            print("PASS 12: HISTORICAL REQUEST CONFLICT REJECTED")

            # TEST 13: Reopen durable state.

            close(store)

            store = SQLiteWitness(
                str(tmp_path / "atomic-main.sqlite3")
            )

            assert store.m1_read_checkpoints() == target
            assert receipt_count(store) == 1
            assert commit(store) == receipt

            print("PASS 13: DURABLE RECEIPT RECOVERY AFTER REOPEN")

            # TEST 14: Historical receipt recovery after expiry.

            expired_time = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch(
                "time.time",
                return_value=expired_time,
            ):

                assert commit(store) == receipt

            assert receipt_count(store) == 1
            assert store.m1_read_checkpoints() == target

            print("PASS 14: EXPIRED HISTORICAL RECEIPT RECOVERED")

            assert_integrity(store)

        finally:

            close(store)

        # TEST 15: Legacy checkpoints cannot gain a receipt.

        store = new_store("atomic-legacy.sqlite3")

        try:

            initialize(store)

            assert store.m1_compare_and_advance_batch(
                expected,
                target,
                proposal_hash=proposal.proposal_hash,
            ) is True

            assert receipt_count(store) == 0

            with pytest.raises(ContractError):
                commit(store)

            assert receipt_count(store) == 0
            assert store.m1_read_checkpoints() == target

            assert_integrity(store)

            print("PASS 15: LEGACY RECEIPT RETROFIT BLOCKED")

        finally:

            close(store)

        # TESTS 16-17: Receipt insertion failure.

        store = new_store("atomic-insertion-failure.sqlite3")

        try:

            initialize(store)

            store.db.execute("""
                CREATE TEMP TRIGGER test_receipt_failure
                BEFORE INSERT ON m1_evidence_commit_receipts
                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'synthetic receipt insertion failure'
                    );
                END
            """)

            with pytest.raises(
                sqlite3.IntegrityError,
                match="synthetic receipt insertion failure",
            ):

                commit(store)

            assert_empty(store)

            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target

            print("PASS 16: RECEIPT INSERTION FAILURE ROLLS BACK CAS")

            store.db.execute(
                "DROP TRIGGER test_receipt_failure"
            )

            recovered = commit(store)

            assert recovered == receipt
            assert receipt_count(store) == 1
            assert store.m1_read_checkpoints() == target

            assert_integrity(store)

            print("PASS 17: FRESH COMMIT AFTER INSERTION FAILURE")

        finally:

            close(store)

        # TEST 18: Fresh expired request must not commit.

        store = new_store("atomic-expired.sqlite3")

        try:

            initialize(store)

            with patch(
                "time.time",
                return_value=breaker.expires_at + 1,
            ):

                with pytest.raises(ContractError):
                    commit(store)

            assert_empty(store)

            print("PASS 18: FRESH EXPIRED REQUEST REJECTED")

            # TEST 19: Expiration after CAS and receipt insertion.

            deadline = min(
                registry.expires_at,
                breaker.expires_at,
            )

            observed = []

            def controlled_clock():

                if receipt_count(store) == 1:

                    observed.append(True)

                    return deadline + 1

                return NOW

            with patch(
                "time.time",
                side_effect=controlled_clock,
            ):

                with pytest.raises(ContractError):
                    commit(store)

            assert observed

            assert_empty(store)

            print("PASS 19: FINAL EXPIRATION ROLLS BACK BOTH WRITES")

            # TEST 20: Valid retry after test clock restoration.

            assert commit(store) == receipt

            assert receipt_count(store) == 1
            assert store.m1_read_checkpoints() == target

            print("PASS 20: VALID RETRY AFTER EXPIRATION ROLLBACK")

            # TEST 21: Proposal remains non-executable.

            assert payload["proposal_state"] == "proposed_only"

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert payload[field] is None

            print("PASS 21: PROPOSAL ONLY INVARIANTS PRESERVED")

            assert_integrity(store)

            print("PASS 22: SQLITE INTEGRITY VERIFIED")

        finally:

            close(store)

    for path in paths:

        path.unlink()

        assert not path.exists()

    print("PASS 23: ALL WITNESS SQLITE HANDLES RELEASED")
    print("PATCH 10E.2 ATOMIC COMMIT ACCEPTANCE: 23/23 PASS")


def test_m1_s2_historical_receipt_high_water_guard(rig, tmp_path):
    from copy import deepcopy
    from dataclasses import asdict
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        path = tmp_path / "historical-high-water.sqlite3"

        store = SQLiteWitness(str(path))

        def commit(**overrides):

            args = {
                **request,
                **overrides,
            }

            return store.m1_commit_control_bound_evidence_batch(
                **args
            )

        def receipts():

            return [
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM "
                    "m1_evidence_commit_receipts "
                    "ORDER BY proposal_hash"
                ).fetchall()
            ]

        def snapshot():

            return (
                deepcopy(store.m1_read_checkpoints()),
                receipts(),
                deepcopy(store.m1_read_registry_state()),
                deepcopy(store.m1_read_circuit_breaker()),
            )

        def reject_state(state, message):

            before = snapshot()

            with patch.object(
                store,
                "m1_read_checkpoints",
                return_value=deepcopy(state),
            ):

                with pytest.raises(ContractError) as err:
                    commit()

                assert message in str(err.value)
                assert not store.db.in_transaction

            assert snapshot() == before

        try:

            # TEST 1: Initialize signed governance controls.

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 1: SIGNED CONTROLS INITIALIZED")

            # TEST 2: Initial atomic commit.

            receipt = commit()

            assert store.m1_read_checkpoints() == target
            assert len(receipts()) == 1

            baseline = snapshot()

            print("PASS 2: INITIAL DURABLE COMMIT VERIFIED")

            # TEST 3: Exact historical recovery.

            assert commit() == receipt
            assert snapshot() == baseline

            print("PASS 3: EXACT HISTORICAL RECOVERY")

            sid = next(iter(target))

            # TEST 4: Missing checkpoint.

            bad = deepcopy(target)
            del bad[sid]

            reject_state(
                bad,
                "global high water source coverage mismatch",
            )

            print("PASS 4: MISSING CHECKPOINT REJECTED")

            # TEST 5: Invalid sequence values.

            for invalid in (
                0,
                -1,
                True,
                "1",
                None,
            ):

                bad = deepcopy(target)
                bad[sid]["sequence"] = invalid

                reject_state(
                    bad,
                    "invalid global high water sequence",
                )

            print("PASS 5: INVALID SEQUENCES REJECTED")

            # TEST 6: Same sequence, altered evidence digest.

            bad = deepcopy(target)

            old_digest = bad[sid]["evidence_digest"]

            bad[sid]["evidence_digest"] = (
                "f" * 64
                if old_digest != "f" * 64
                else "e" * 64
            )

            reject_state(
                bad,
                "global checkpoint identity mismatch",
            )

            print("PASS 6: EVIDENCE DIGEST SUBSTITUTION REJECTED")

            # TEST 7: Same sequence, altered proposal hash.

            bad = deepcopy(target)

            bad[sid]["proposal_hash"] = (
                "f" * 64
                if proposal.proposal_hash != "f" * 64
                else "e" * 64
            )

            reject_state(
                bad,
                "global checkpoint identity mismatch",
            )

            print("PASS 7: PROPOSAL HASH SUBSTITUTION REJECTED")

            # TEST 8: Same sequence, altered tip height.

            bad = deepcopy(target)
            bad[sid]["tip_height"] += 1

            reject_state(
                bad,
                "global checkpoint identity mismatch",
            )

            print("PASS 8: TIP HEIGHT SUBSTITUTION REJECTED")

            # TEST 9: Same sequence, altered tip hash.

            bad = deepcopy(target)

            old_tip = bad[sid]["tip_hash"]

            bad[sid]["tip_hash"] = (
                "f" * 64
                if old_tip != "f" * 64
                else "e" * 64
            )

            reject_state(
                bad,
                "global checkpoint identity mismatch",
            )

            print("PASS 9: TIP HASH SUBSTITUTION REJECTED")

            # TEST 10: Unverified newer sequence.

            bad = deepcopy(target)
            bad[sid]["sequence"] += 1

            reject_state(
                bad,
                "unverified global checkpoint advancement",
            )

            print("PASS 10: UNVERIFIED NEWER STATE REJECTED")

            # TEST 11: Every source must match.

            for source_id in target:

                bad = deepcopy(target)
                del bad[source_id]

                reject_state(
                    bad,
                    "global high water source coverage mismatch",
                )

            print("PASS 11: ALL SOURCE CHECKPOINTS REQUIRED")

            # TEST 12: Historical recovery after expiration.

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch(
                "time.time",
                return_value=expired,
            ):

                assert commit() == receipt

                bad = deepcopy(target)
                del bad[sid]

                reject_state(
                    bad,
                    "global high water source coverage mismatch",
                )

            assert snapshot() == baseline

            print("PASS 12: EXPIRY DOES NOT BYPASS HIGH WATER GUARD")

            # TEST 13: Reopen durable state.

            store.db.close()
            store = SQLiteWitness(str(path))

            assert snapshot() == baseline
            assert commit() == receipt

            print("PASS 13: EXACT RECOVERY AFTER REOPEN")

            # TEST 14: Real database advancement.
            # Uses only the isolated temporary Witness.

            advanced = deepcopy(target)

            next_proposal = (
                "a" * 64
                if proposal.proposal_hash != "a" * 64
                else "b" * 64
            )

            for checkpoint in advanced.values():

                checkpoint["sequence"] += 1
                checkpoint["tip_height"] += 1
                checkpoint["proposal_hash"] = next_proposal

            assert store.m1_compare_and_advance_batch(
                target,
                advanced,
                proposal_hash=next_proposal,
            ) is True

            assert store.m1_read_checkpoints() == advanced

            advanced_snapshot = snapshot()

            with pytest.raises(ContractError) as err:
                commit()

            assert (
                "unverified global checkpoint advancement"
                in str(err.value)
            )

            assert snapshot() == advanced_snapshot

            print("PASS 14: REAL NEWER CHECKPOINT STATE REJECTED")

            # TEST 15: Receipt still immutable and unchanged.

            assert receipts() == baseline[1]
            assert len(receipts()) == 1

            print("PASS 15: ORIGINAL RECEIPT PRESERVED")

            # TEST 16: No transaction leakage.

            assert not store.db.in_transaction

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            print("PASS 16: SQLITE INTEGRITY VERIFIED")

            # TEST 17: Proposal-only invariants.

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert proposal.payload[field] is None

            print("PASS 17: PROPOSAL ONLY INVARIANTS PRESERVED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        path.unlink()

        assert not path.exists()

        print("PASS 18: WITNESS SQLITE HANDLE RELEASED")

    print("PATCH 10E.3B HISTORICAL GUARD ACCEPTANCE: 18/18 PASS")


def test_m1_s2_positive_sequence_receipt_rollback(rig, tmp_path):
    from copy import deepcopy
    from dataclasses import asdict
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    def make_request(proposal):

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    with patch("time.time", return_value=NOW):

        # TEST 1: Real sequence-1 proposal.

        first_envelopes = make_envelopes(rig)

        first = monitor.propose(
            rig["candidate"],
            first_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request1 = make_request(first)

        assert all(
            item["sequence"] == 1
            for item in request1["target"].values()
        )

        print("PASS 1: REAL SEQUENCE ONE PROPOSAL")

        # TEST 2: Real sequence-2 proposal.

        next_snapshot = _snapshot()

        next_snapshot["chain"] = {
            "tip_height": 138,
            "tip_hash": "e" * 64,
            "anchor_height": 137,
            "anchor_hash": TIP,
        }

        next_snapshot["outpoint"]["confirmations"] = 7

        next_snapshot["reserve"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_snapshot["accounting"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_envelopes = make_envelopes(
            rig,
            snapshot=next_snapshot,
            sequence=2,
            previous_by_source={
                item.source_id: item.digest
                for item in first_envelopes
            },
        )

        second = monitor.propose(
            rig["candidate"],
            next_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request2 = make_request(second)

        assert second.proposal_hash != first.proposal_hash

        assert all(
            item["sequence"] == 2
            for item in request2["target"].values()
        )

        print("PASS 2: REAL SEQUENCE TWO PROPOSAL")

        # TEST 3: Exact predecessor linkage.

        assert request2["expected"] == request1["target"]

        assert set(request1["target"]) == set(
            request2["target"]
        )

        print("PASS 3: EXACT PREDECESSOR LINKAGE")

        path = tmp_path / "positive-sequence-rollback.sqlite3"

        store = SQLiteWitness(str(path))

        def commit(request):

            return store.m1_commit_control_bound_evidence_batch(
                **request
            )

        def receipts():

            return [
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM "
                    "m1_evidence_commit_receipts "
                    "ORDER BY proposal_hash"
                ).fetchall()
            ]

        def snapshot():

            return (
                deepcopy(store.m1_read_checkpoints()),
                receipts(),
                deepcopy(store.m1_read_registry_state()),
                deepcopy(store.m1_read_circuit_breaker()),
            )

        def reject(request, message):

            before = snapshot()

            with pytest.raises(ContractError) as err:
                commit(request)

            assert message in str(err.value)
            assert snapshot() == before
            assert not store.db.in_transaction

        try:

            # TEST 4: Signed controls initialization.

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 4: SIGNED CONTROLS INITIALIZED")

            # TEST 5: First atomic commit.

            receipt1 = commit(request1)

            assert len(receipts()) == 1

            assert (
                store.m1_read_checkpoints()
                == request1["target"]
            )

            print("PASS 5: FIRST CONTROL BOUND COMMIT")

            # TEST 6: Second atomic commit.

            receipt2 = commit(request2)

            assert len(receipts()) == 2

            assert (
                store.m1_read_checkpoints()
                == request2["target"]
            )

            assert receipt1 != receipt2

            healthy = snapshot()

            print("PASS 6: SECOND CONTROL BOUND COMMIT")

            # TEST 7: Latest receipt recovery.

            assert commit(request2) == receipt2
            assert snapshot() == healthy

            print("PASS 7: LATEST HISTORICAL RECEIPT RECOVERED")

            # TEST 8: Verified older receipt recovery.

            assert commit(request1) == receipt1
            assert snapshot() == healthy
            assert not store.db.in_transaction

            with patch(
                "time.time",
                return_value=max(
                    registry.expires_at,
                    breaker.expires_at,
                ) + 1,
            ):
                assert commit(request1) == receipt1
                assert snapshot() == healthy
                assert not store.db.in_transaction

            print("PASS 8: VERIFIED OLDER RECEIPT RECOVERED WITHOUT WRITES")

            # TEST 9: Simulated positive-sequence rollback.

            with patch.object(
                store,
                "m1_read_checkpoints",
                return_value=deepcopy(request1["target"]),
            ):

                with pytest.raises(ContractError) as err:
                    commit(request2)

                assert (
                    "global checkpoint rollback detected"
                    in str(err.value)
                )

                assert not store.db.in_transaction

                with pytest.raises(
                    ContractError,
                    match="global checkpoint rollback detected",
                ):
                    commit(request1)

                assert not store.db.in_transaction

            assert snapshot() == healthy

            print("PASS 9: POSITIVE SEQUENCE ROLLBACK REJECTED")

            # TEST 10: Rollback of a single source.

            for sid in request2["target"]:

                mixed = deepcopy(request2["target"])

                mixed[sid] = deepcopy(
                    request1["target"][sid]
                )

                with patch.object(
                    store,
                    "m1_read_checkpoints",
                    return_value=mixed,
                ):

                    with pytest.raises(ContractError) as err:
                        commit(request2)

                    assert (
                        "global checkpoint rollback detected"
                        in str(err.value)
                    )

                    assert not store.db.in_transaction

                assert snapshot() == healthy

            print("PASS 10: PARTIAL SOURCE ROLLBACK REJECTED")

            # TEST 11: Real on-disk checkpoint rollback.
            # Deliberate fault injection on this temporary DB only.

            with store.lock:

                store.db.execute("BEGIN IMMEDIATE")

                try:

                    for sid, checkpoint in request1["target"].items():

                        result = store.db.execute(
                            "UPDATE m1_evidence_checkpoints "
                            "SET sequence=?, evidence_digest=?, "
                            "tip_height=?, tip_hash=?, proposal_hash=? "
                            "WHERE source_id=?",
                            (
                                checkpoint["sequence"],
                                checkpoint["evidence_digest"],
                                checkpoint["tip_height"],
                                checkpoint["tip_hash"],
                                checkpoint["proposal_hash"],
                                sid,
                            ),
                        )

                        assert result.rowcount == 1

                    store.db.execute("COMMIT")

                except BaseException:

                    if store.db.in_transaction:
                        store.db.execute("ROLLBACK")

                    raise

            assert (
                store.m1_read_checkpoints()
                == request1["target"]
            )

            assert len(receipts()) == 2

            print("PASS 11: ISOLATED ROLLBACK FAULT INJECTED")

            # TEST 12: Real rolled-back state rejected.

            reject(
                request2,
                "global checkpoint rollback detected",
            )

            reject(
                request1,
                "global checkpoint rollback detected",
            )

            print("PASS 12: DURABLE POSITIVE ROLLBACK REJECTED")

            # TEST 13: Reopen does not bypass rollback guard.

            corrupted = snapshot()

            store.db.close()
            store = SQLiteWitness(str(path))

            assert snapshot() == corrupted

            reject(
                request2,
                "global checkpoint rollback detected",
            )

            reject(
                request1,
                "global checkpoint rollback detected",
            )

            print("PASS 13: ROLLBACK REJECTION SURVIVES REOPEN")

            # TEST 14: Expiration does not bypass rollback guard.

            with patch(
                "time.time",
                return_value=max(
                    registry.expires_at,
                    breaker.expires_at,
                ) + 1,
            ):

                reject(
                    request2,
                    "global checkpoint rollback detected",
                )

                reject(
                    request1,
                    "global checkpoint rollback detected",
                )

            print("PASS 14: NEITHER EXPIRED RECEIPT CAN BYPASS ROLLBACK")

            # TEST 15: Both immutable receipts remain intact.

            assert receipts() == healthy[1]

            assert (
                store.m1_read_registry_state()
                == registry_target
            )

            assert (
                store.m1_read_circuit_breaker()
                == breaker_target
            )

            print("PASS 15: RECEIPTS AND CONTROLS PRESERVED")

            # TEST 16: Proposal-only invariants.

            for proposal in (first, second):

                assert (
                    proposal.payload["proposal_state"]
                    == "proposed_only"
                )

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):

                    assert proposal.payload[field] is None

            print("PASS 16: PROPOSAL ONLY INVARIANTS PRESERVED")

            # TEST 17: Physical SQLite integrity.

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            print("PASS 17: SQLITE INTEGRITY VERIFIED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        path.unlink()

        assert not path.exists()

        print("PASS 18: TEMPORARY FAULT DATABASE REMOVED")

    print("PATCH 10E.4A POSITIVE ROLLBACK ACCEPTANCE: 18/18 PASS")


def test_m1_s2_immutable_commit_history_storage(tmp_path):
    import json
    import sqlite3

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
    )

    path = tmp_path / "immutable-history-storage.sqlite3"

    store = SQLiteWitness(str(path))

    receipt_table = "m1_evidence_commit_receipts"
    archive_table = "m1_evidence_commit_requests"
    history_table = "m1_evidence_commit_history"

    proposal1 = "a" * 64
    proposal2 = "b" * 64

    digest1 = "c" * 64
    digest2 = "d" * 64

    timestamp = 1800000000

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )

    def checkpoint(sequence, proposal_hash):

        return {
            "sequence": sequence,
            "evidence_digest": "e" * 64,
            "tip_height": 136 + sequence,
            "tip_hash": "f" * 64,
            "proposal_hash": proposal_hash,
        }

    first = checkpoint(1, proposal1)
    second = checkpoint(2, proposal2)

    def insert_receipt(proposal, digest):

        receipt = {
            "proposal_hash": proposal,
            "request_digest": digest,
            "registry_revision": 1,
            "registry_digest": "1" * 64,
            "root_fingerprint": "2" * 64,
            "breaker_version": 1,
            "breaker_digest": "3" * 64,
            "committed_at": timestamp,
        }

        store.db.execute(
            "INSERT INTO " + receipt_table +
            " (proposal_hash, request_digest, "
            "registry_revision, registry_digest, "
            "root_fingerprint, breaker_version, "
            "breaker_digest, receipt_json, committed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                proposal,
                digest,
                1,
                "1" * 64,
                "2" * 64,
                1,
                "3" * 64,
                canonical(receipt),
                timestamp,
            ),
        )

    def insert_archive(
        proposal,
        digest,
        *,
        committed_at=timestamp,
        request_json=None,
        replace=False,
    ):

        if request_json is None:

            request_json = canonical({
                "synthetic_storage_test": True,
                "proposal_hash": proposal,
            })

        operation = (
            "INSERT OR REPLACE"
            if replace else "INSERT"
        )

        store.db.execute(
            operation + " INTO " + archive_table +
            " (proposal_hash, request_digest, "
            "request_json, committed_at) "
            "VALUES (?, ?, ?, ?)",
            (
                proposal,
                digest,
                request_json,
                committed_at,
            ),
        )

    def insert_history(
        source_id,
        sequence,
        proposal,
        digest,
        old,
        new,
        *,
        committed_at=timestamp,
        replace=False,
    ):

        operation = (
            "INSERT OR REPLACE"
            if replace else "INSERT"
        )

        store.db.execute(
            operation + " INTO " + history_table +
            " (source_id, sequence, proposal_hash, "
            "request_digest, expected_json, "
            "target_json, committed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                source_id,
                sequence,
                proposal,
                digest,
                canonical(old),
                canonical(new),
                committed_at,
            ),
        )

    def count(table):

        return store.db.execute(
            "SELECT COUNT(*) FROM " + table
        ).fetchone()[0]

    def snapshot():

        return tuple(
            tuple(
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM " + table +
                    " ORDER BY rowid"
                ).fetchall()
            )
            for table in (
                receipt_table,
                archive_table,
                history_table,
            )
        )

    def rejects(operation, message=None):

        before = snapshot()

        with pytest.raises(sqlite3.IntegrityError) as err:

            operation()

        if message is not None:

            assert message in str(err.value)

        assert snapshot() == before
        assert not store.db.in_transaction

    try:

        # TEST 1: New storage tables exist.

        tables = {
            row[0]
            for row in store.db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'"
            )
        }

        assert {
            receipt_table,
            archive_table,
            history_table,
        }.issubset(tables)

        print("PASS 1: ALL HISTORY STORAGE TABLES EXIST")

        # TEST 2: Exact archive columns.

        archive_columns = [
            row["name"]
            for row in store.db.execute(
                "PRAGMA table_info(" + archive_table + ")"
            )
        ]

        assert archive_columns == [
            "proposal_hash",
            "request_digest",
            "request_json",
            "committed_at",
        ]

        print("PASS 2: EXACT REQUEST ARCHIVE SCHEMA")

        # TEST 3: Exact history columns.

        history_columns = [
            row["name"]
            for row in store.db.execute(
                "PRAGMA table_info(" + history_table + ")"
            )
        ]

        assert history_columns == [
            "source_id",
            "sequence",
            "proposal_hash",
            "request_digest",
            "expected_json",
            "target_json",
            "committed_at",
        ]

        print("PASS 3: EXACT SOURCE HISTORY SCHEMA")

        # TEST 4: All eight immutable/linkage triggers.

        triggers = {
            row[0]
            for row in store.db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='trigger'"
            )
        }

        required_triggers = {
            "m1_evidence_commit_request_no_update",
            "m1_evidence_commit_request_no_delete",
            "m1_evidence_commit_request_no_replace",
            "m1_evidence_commit_request_receipt_required",
            "m1_evidence_commit_history_no_update",
            "m1_evidence_commit_history_no_delete",
            "m1_evidence_commit_history_no_replace",
            "m1_evidence_commit_history_archive_required",
        }

        assert required_triggers.issubset(triggers)

        print("PASS 4: ALL EIGHT HISTORY TRIGGERS EXIST")

        # TEST 5: Proposal lookup index.

        indexes = {
            row[0]
            for row in store.db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='index'"
            )
        }

        assert (
            "m1_evidence_commit_history_proposal_idx"
            in indexes
        )

        print("PASS 5: PROPOSAL HISTORY INDEX EXISTS")

        # TEST 6: No automatic backfill.

        assert count(receipt_table) == 0
        assert count(archive_table) == 0
        assert count(history_table) == 0

        print("PASS 6: NO AUTOMATIC HISTORY BACKFILL")

        # TEST 7: Archive requires matching receipt.

        rejects(
            lambda: insert_archive(proposal1, digest1),
            "M1 matching commit receipt required",
        )

        print("PASS 7: ORPHAN ARCHIVE REJECTED")

        # TEST 8: Receipt alone is insufficient for history.

        insert_receipt(proposal1, digest1)

        rejects(
            lambda: insert_history(
                "observer-1",
                1,
                proposal1,
                digest1,
                None,
                first,
            ),
            "M1 matching request and receipt required",
        )

        print("PASS 8: HISTORY WITHOUT ARCHIVE REJECTED")

        # TEST 9: Incorrect archive digest.

        rejects(
            lambda: insert_archive(proposal1, digest2),
            "M1 matching commit receipt required",
        )

        print("PASS 9: ARCHIVE DIGEST MISMATCH REJECTED")

        # TEST 10: Incorrect archive timestamp.

        rejects(
            lambda: insert_archive(
                proposal1,
                digest1,
                committed_at=timestamp + 1,
            ),
            "M1 matching commit receipt required",
        )

        print("PASS 10: ARCHIVE TIMESTAMP MISMATCH REJECTED")

        # TEST 11: Valid linked archive.

        insert_archive(proposal1, digest1)

        assert count(archive_table) == 1

        print("PASS 11: MATCHING ARCHIVE INSERTED")

        # TEST 12: Incorrect history digest.

        rejects(
            lambda: insert_history(
                "observer-1",
                1,
                proposal1,
                digest2,
                None,
                first,
            ),
            "M1 matching request and receipt required",
        )

        print("PASS 12: HISTORY DIGEST MISMATCH REJECTED")

        # TEST 13: Incorrect history timestamp.

        rejects(
            lambda: insert_history(
                "observer-1",
                1,
                proposal1,
                digest1,
                None,
                first,
                committed_at=timestamp + 1,
            ),
            "M1 matching request and receipt required",
        )

        print("PASS 13: HISTORY TIMESTAMP MISMATCH REJECTED")

        # TEST 14: Multi-source history.

        for sid in ("observer-1", "observer-2"):

            insert_history(
                sid,
                1,
                proposal1,
                digest1,
                None,
                first,
            )

        assert count(history_table) == 2

        print("PASS 14: MULTI SOURCE HISTORY INSERTED")

        # TEST 15: Archive UPDATE rejection.

        rejects(
            lambda: store.db.execute(
                "UPDATE " + archive_table +
                " SET request_json='{}'"
            ),
            "M1 commit requests are immutable",
        )

        print("PASS 15: ARCHIVE UPDATE REJECTED")

        # TEST 16: Archive DELETE rejection.

        rejects(
            lambda: store.db.execute(
                "DELETE FROM " + archive_table
            ),
            "M1 commit requests are immutable",
        )

        print("PASS 16: ARCHIVE DELETE REJECTED")

        # TEST 17: Archive replacement rejection.

        rejects(
            lambda: insert_archive(
                proposal1,
                digest1,
                replace=True,
            ),
            "M1 commit request already exists",
        )

        print("PASS 17: ARCHIVE REPLACE REJECTED")

        # TEST 18: History UPDATE rejection.

        rejects(
            lambda: store.db.execute(
                "UPDATE " + history_table +
                " SET target_json='{}'"
            ),
            "M1 commit history is immutable",
        )

        print("PASS 18: HISTORY UPDATE REJECTED")

        # TEST 19: History DELETE rejection.

        rejects(
            lambda: store.db.execute(
                "DELETE FROM " + history_table
            ),
            "M1 commit history is immutable",
        )

        print("PASS 19: HISTORY DELETE REJECTED")

        # TEST 20: History replacement rejection.

        rejects(
            lambda: insert_history(
                "observer-1",
                1,
                proposal1,
                digest1,
                None,
                first,
                replace=True,
            ),
            "M1 commit history already exists",
        )

        print("PASS 20: HISTORY REPLACE REJECTED")

        # TEST 21: Duplicate source/proposal pair.

        rejects(
            lambda: insert_history(
                "observer-1",
                2,
                proposal1,
                digest1,
                first,
                second,
            ),
            "M1 commit history already exists",
        )

        print("PASS 21: DUPLICATE SOURCE PROPOSAL REJECTED")

        # TEST 22: Duplicate source/sequence pair.

        insert_receipt(proposal2, digest2)
        insert_archive(proposal2, digest2)

        rejects(
            lambda: insert_history(
                "observer-1",
                1,
                proposal2,
                digest2,
                first,
                second,
            ),
            "M1 commit history already exists",
        )

        print("PASS 22: DUPLICATE SOURCE SEQUENCE REJECTED")

        # TEST 23: Non-positive sequence rejected.

        rejects(
            lambda: insert_history(
                "observer-3",
                0,
                proposal2,
                digest2,
                None,
                second,
            )
        )

        print("PASS 23: NON POSITIVE SEQUENCE REJECTED")

        # TEST 24: Empty source rejected.

        rejects(
            lambda: insert_history(
                "",
                1,
                proposal2,
                digest2,
                None,
                second,
            )
        )

        print("PASS 24: EMPTY SOURCE REJECTED")

        # TEST 25: Stage valid second history,
        # then roll back.

        before = snapshot()

        store.db.execute("BEGIN IMMEDIATE")

        try:

            insert_history(
                "observer-1",
                2,
                proposal2,
                digest2,
                first,
                second,
            )

            assert count(history_table) == 3

            with __import__(str().join(map(chr,[99,111,110,116,101,120,116,108,105,98]))).closing(sqlite3.connect(str(path))) as reader:

                assert reader.execute(
                    "SELECT COUNT(*) FROM " + history_table
                ).fetchone()[0] == 2

        finally:

            store.db.execute("ROLLBACK")

        assert snapshot() == before

        print("PASS 25: STAGED HISTORY INVISIBLE AND ROLLED BACK")

        # TEST 26: Persist second sequence for both sources.

        store.db.execute("BEGIN IMMEDIATE")

        try:

            for sid in ("observer-1", "observer-2"):

                insert_history(
                    sid,
                    2,
                    proposal2,
                    digest2,
                    first,
                    second,
                )

            store.db.execute("COMMIT")

        except BaseException:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            raise

        assert count(receipt_table) == 2
        assert count(archive_table) == 2
        assert count(history_table) == 4

        print("PASS 26: TWO SEQUENCE HISTORY PERSISTED")

        # TEST 27: Stored predecessor identity.

        for sid in ("observer-1", "observer-2"):

            rows = store.db.execute(
                "SELECT sequence, expected_json, target_json "
                "FROM " + history_table +
                " WHERE source_id=? ORDER BY sequence",
                (sid,),
            ).fetchall()

            assert len(rows) == 2
            assert rows[0]["sequence"] == 1
            assert rows[1]["sequence"] == 2

            assert json.loads(
                rows[0]["expected_json"]
            ) is None

            assert (
                rows[0]["target_json"]
                == rows[1]["expected_json"]
            )

        print("PASS 27: PREDECESSOR RECORDS PRESERVED")

        # TEST 28: Durable state after reopening.

        healthy = snapshot()

        store.db.close()
        store = SQLiteWitness(str(path))

        assert snapshot() == healthy

        print("PASS 28: HISTORY SURVIVES REOPEN")

        # TEST 29: Immutable guards survive reopening.

        rejects(
            lambda: store.db.execute(
                "DELETE FROM " + history_table
            ),
            "M1 commit history is immutable",
        )

        rejects(
            lambda: store.db.execute(
                "DELETE FROM " + archive_table
            ),
            "M1 commit requests are immutable",
        )

        print("PASS 29: IMMUTABILITY SURVIVES REOPEN")

        # TEST 30: Existing execution/evidence state
        # has not been advanced.

        assert store.m1_read_checkpoints() == {}

        assert store.m1_read_registry_state() is None

        assert store.m1_read_circuit_breaker() is None

        assert count("witness_state") == 0

        print("PASS 30: EXISTING STATE NAMESPACES UNCHANGED")

        # TEST 31: SQLite integrity.

        assert store.db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

        assert not store.db.in_transaction

        print("PASS 31: SQLITE INTEGRITY VERIFIED")

    finally:

        if store.db.in_transaction:
            store.db.execute("ROLLBACK")

        store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 32: TEMPORARY HISTORY DATABASE REMOVED")

    print("PATCH 10E.5B HISTORY STORAGE ACCEPTANCE: 32/32 PASS")


def test_m1_s2_four_component_atomic_commit(rig, tmp_path):
    from dataclasses import asdict
    from contextlib import closing
    from unittest.mock import patch
    import sqlite3

    from services.settlement_intent_m1 import (
        _canonical,
        _sha256,
    )

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    paths = []

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
        }

        archive_bytes = _canonical(request)

        reference_digest = _sha256(
            b"thronos/m1/evidence-commit-request/v2"
            + bytes([10])
            + archive_bytes
        )

        source_count = len(target)

        assert source_count >= 2

        full_counts = (
            source_count,
            1,
            1,
            source_count,
        )

        empty_counts = (0, 0, 0, 0)

        def counts(connection):

            return tuple(
                connection.execute(
                    "SELECT COUNT(*) FROM " + table
                ).fetchone()[0]
                for table in tables
            )

        def snapshot(store):

            return tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            )

        def initialize(store):

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

        def new_store(filename):

            path = tmp_path / filename

            paths.append(path)

            store = SQLiteWitness(str(path))

            try:
                initialize(store)
            except BaseException:
                store.db.close()
                raise

            return store

        def commit(store):

            return store.m1_commit_control_bound_evidence_batch(
                **request,
                **root_config,
            )

        def close(store):

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        def assert_controls(store):

            assert (
                store.m1_read_registry_state()
                == registry_target
            )

            assert (
                store.m1_read_circuit_breaker()
                == breaker_target
            )

        def assert_empty(store):

            assert counts(store.db) == empty_counts

            assert store.m1_read_checkpoints() == {}

            assert not store.db.in_transaction

            assert_controls(store)

        def assert_integrity(store):

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

        # TEST 1: Valid signed proposal and controls.

        store = new_store("four-component-main.sqlite3")

        try:

            assert_empty(store)

            print("PASS 1: SIGNED CONTROLS AND EMPTY BASELINE")

            # TEST 2: All four components commit.

            receipt = commit(store)

            assert counts(store.db) == full_counts

            assert (
                store.m1_read_checkpoints()
                == target
            )

            print("PASS 2: ALL FOUR COMPONENTS COMMITTED")

            # TEST 3: Exact canonical request archive.

            row = store.db.execute(
                "SELECT * FROM "
                "m1_evidence_commit_requests "
                "WHERE proposal_hash=?",
                (proposal.proposal_hash,),
            ).fetchone()

            assert dict(row) == {
                "proposal_hash": proposal.proposal_hash,
                "request_digest": reference_digest,
                "request_json": archive_bytes.decode("ascii"),
                "committed_at": receipt["committed_at"],
            }

            assert json.loads(row["request_json"]) == request

            print("PASS 3: EXACT CANONICAL REQUEST ARCHIVE")

            # TEST 4: Independently recomputed digest.

            assert _sha256(
                b"thronos/m1/evidence-commit-request/v2"
                + bytes([10])
                + row["request_json"].encode("ascii")
            ) == receipt["request_digest"]

            print("PASS 4: ARCHIVE DIGEST RECOMPUTED")

            # TEST 5: Complete per-source history.

            rows = store.db.execute(
                "SELECT * FROM "
                "m1_evidence_commit_history "
                "WHERE proposal_hash=? "
                "ORDER BY source_id",
                (proposal.proposal_hash,),
            ).fetchall()

            assert len(rows) == source_count

            assert {
                row["source_id"] for row in rows
            } == set(target)

            print("PASS 5: COMPLETE SOURCE HISTORY COVERAGE")

            # TEST 6: Exact history identity.

            for row in rows:

                sid = row["source_id"]

                assert dict(row) == {
                    "source_id": sid,
                    "sequence": target[sid]["sequence"],
                    "proposal_hash": proposal.proposal_hash,
                    "request_digest": reference_digest,
                    "expected_json":
                        _canonical(expected[sid]).decode("ascii"),
                    "target_json":
                        _canonical(target[sid]).decode("ascii"),
                    "committed_at": receipt["committed_at"],
                }

            print("PASS 6: EXACT SOURCE HISTORY IDENTITY")

            # TEST 7: External connection sees all components.

            with closing(
                sqlite3.connect(str(store.path))
            ) as reader:

                assert counts(reader) == full_counts

            print("PASS 7: ALL COMPONENTS EXTERNALLY VISIBLE")

            # TEST 8: Exact replay causes no writes.

            healthy = snapshot(store)

            assert commit(store) == receipt

            assert snapshot(store) == healthy

            print("PASS 8: EXACT REPLAY DOES NOT DUPLICATE HISTORY")

            # TEST 9: Durable recovery after reopening.

            close(store)

            store = SQLiteWitness(
                str(tmp_path / "four-component-main.sqlite3")
            )

            assert snapshot(store) == healthy

            assert commit(store) == receipt

            assert snapshot(store) == healthy

            assert_integrity(store)

            print("PASS 9: FOUR COMPONENTS SURVIVE REOPEN")

        finally:

            close(store)

        # TESTS 10-15: Failures at different write stages.

        failure_cases = (
            (
                "receipt-failure",
                "m1_evidence_commit_receipts",
                "1",
                empty_counts[:1] + (0, 0, 0),
            ),
            (
                "archive-failure",
                "m1_evidence_commit_requests",
                "1",
                (source_count, 1, 0, 0),
            ),
            (
                "partial-history-failure",
                "m1_evidence_commit_history",
                "(SELECT COUNT(*) FROM "
                "m1_evidence_commit_history) = 1",
                (source_count, 1, 1, 1),
            ),
        )

        for index, case in enumerate(failure_cases):

            label, table, condition, staged = case

            store = new_store(label + ".sqlite3")

            observed = []

            try:

                def observe_failure():

                    observed.append(counts(store.db))

                    return 1

                store.db.create_function(
                    "observe_test_failure",
                    0,
                    observe_failure,
                )

                store.db.execute(
                    "CREATE TEMP TRIGGER injected_failure "
                    "BEFORE INSERT ON " + table
                    + " WHEN " + condition
                    + " BEGIN "
                    "SELECT observe_test_failure(); "
                    "SELECT RAISE(ABORT, "
                    "'synthetic atomic write failure'); "
                    "END"
                )

                with pytest.raises(
                    sqlite3.IntegrityError,
                    match="synthetic atomic write failure",
                ):

                    commit(store)

                assert observed

                if index == 0:

                    assert observed[-1] == (
                        source_count, 0, 0, 0
                    )

                else:

                    assert observed[-1] == staged

                assert_empty(store)

                assert_integrity(store)

                print(
                    "PASS " + str(10 + index * 2)
                    + ": " + label.upper()
                    + " ROLLS BACK ALL COMPONENTS"
                )

                store.db.execute(
                    "DROP TRIGGER injected_failure"
                )

                assert commit(store) == receipt

                assert counts(store.db) == full_counts

                assert_integrity(store)

                print(
                    "PASS " + str(11 + index * 2)
                    + ": VALID RETRY AFTER "
                    + label.upper()
                )

            finally:

                close(store)

        # TEST 16: Expiration after all four writes.

        store = new_store("final-expiration.sqlite3")

        observed = []

        deadline = min(
            registry.expires_at,
            breaker.expires_at,
        )

        def controlled_clock():

            if counts(store.db) == full_counts:

                observed.append(True)

                return deadline + 1

            return NOW

        try:

            with patch(
                "time.time",
                side_effect=controlled_clock,
            ):

                with pytest.raises(ContractError):

                    commit(store)

            assert observed

            assert_empty(store)

            assert_integrity(store)

            print("PASS 16: FINAL EXPIRATION ROLLS BACK ALL FOUR")

            # TEST 17: Retry after expiration fault.

            assert commit(store) == receipt

            assert counts(store.db) == full_counts

            print("PASS 17: VALID RETRY AFTER EXPIRATION")

            # TEST 18: Controls remain unchanged.

            assert_controls(store)

            print("PASS 18: GOVERNANCE CONTROLS PRESERVED")

            # TEST 19: No execution state created.

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert proposal.payload[field] is None

            print("PASS 19: PROPOSAL ONLY INVARIANTS PRESERVED")

            # TEST 20: Final structural integrity.

            assert_integrity(store)

            print("PASS 20: SQLITE INTEGRITY VERIFIED")

        finally:

            close(store)

    # TEST 21: Explicit cleanup of every test database.

    for path in paths:

        path.unlink()

        assert not path.exists()

    print("PASS 21: ALL TEMPORARY DATABASES REMOVED")

    print("PATCH 10E.6B FOUR COMPONENT ACCEPTANCE: 21/21 PASS")


def test_m1_s2_historical_archive_verification(rig, tmp_path):
    from dataclasses import asdict
    from unittest.mock import patch
    from contextlib import closing
    from copy import deepcopy
    import sqlite3

    from services.settlement_intent_m1 import _canonical

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    path = tmp_path / "historical-archive-verification.sqlite3"

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
        }

        assert len(target) >= 2

        store = SQLiteWitness(str(path))

        def commit():

            return store.m1_commit_control_bound_evidence_batch(
                **request,
                **root_config,
            )

        def snapshot():

            return tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            )

        try:

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            receipt = commit()

            healthy = snapshot()

            print("PASS 1: VALID FOUR COMPONENT COMMIT")

            assert commit() == receipt
            assert snapshot() == healthy

            print("PASS 2: EXACT HISTORICAL RECOVERY")

            # Read-only helper must require a transaction.

            with pytest.raises(
                ContractError,
                match="active transaction required",
            ):

                store._m1_verify_archived_evidence_commit_locked(
                    request=request,
                    receipt=receipt,
                )

            print("PASS 3: TRANSACTION REQUIRED")

            archive = dict(
                store.db.execute(
                    "SELECT * FROM "
                    "m1_evidence_commit_requests "
                    "WHERE proposal_hash=?",
                    (proposal.proposal_hash,),
                ).fetchone()
            )

            history = [
                dict(row)
                for row in store.db.execute(
                    "SELECT * FROM "
                    "m1_evidence_commit_history "
                    "WHERE proposal_hash=? "
                    "ORDER BY source_id",
                    (proposal.proposal_hash,),
                ).fetchall()
            ]

            # Proxy only the archive/history query results.
            # Actual SQLite transaction handling is preserved.

            class Rows:

                def __init__(self, value):
                    self.value = value

                def fetchone(self):
                    return self.value

                def fetchall(self):
                    return self.value

            class ReadProxy:

                def __init__(
                    self,
                    connection,
                    archive_row,
                    history_rows,
                ):

                    self.connection = connection
                    self.archive_row = archive_row
                    self.history_rows = history_rows

                def __getattr__(self, name):

                    return getattr(self.connection, name)

                def execute(self, sql, *args, **kwargs):

                    normalized = " ".join(
                        sql.upper().split()
                    )

                    if normalized.startswith("SELECT "):

                        if (
                            "FROM M1_EVIDENCE_COMMIT_REQUESTS "
                            in normalized + " "
                        ):

                            return Rows(
                                deepcopy(self.archive_row)
                            )

                        if (
                            "FROM M1_EVIDENCE_COMMIT_HISTORY "
                            in normalized + " "
                        ):

                            return Rows(
                                deepcopy(self.history_rows)
                            )

                    return self.connection.execute(
                        sql,
                        *args,
                        **kwargs,
                    )

            def reject(
                message,
                *,
                archive_row=archive,
                history_rows=history,
            ):

                before = snapshot()

                real_db = store.db

                proxy = ReadProxy(
                    real_db,
                    archive_row,
                    history_rows,
                )

                with patch.object(store, "db", proxy):

                    with pytest.raises(
                        ContractError
                    ) as err:

                        commit()

                    assert message in str(err.value)
                    assert not real_db.in_transaction

                assert snapshot() == before

            reject(
                "historical canonical archive missing",
                archive_row=None,
            )

            print("PASS 4: MISSING ARCHIVE REJECTED")

            bad = deepcopy(archive)
            bad["request_digest"] = "0" * 64

            reject(
                "historical archive metadata mismatch",
                archive_row=bad,
            )

            print("PASS 5: ARCHIVE DIGEST SUBSTITUTION REJECTED")

            bad = deepcopy(archive)
            bad["committed_at"] += 1

            reject(
                "historical archive metadata mismatch",
                archive_row=bad,
            )

            print("PASS 6: ARCHIVE TIMESTAMP SUBSTITUTION REJECTED")

            bad = deepcopy(archive)
            bad["proposal_hash"] = "0" * 64

            reject(
                "historical archive metadata mismatch",
                archive_row=bad,
            )

            print("PASS 7: ARCHIVE PROPOSAL SUBSTITUTION REJECTED")

            bad = deepcopy(archive)
            bad["request_json"] += " "

            reject(
                "noncanonical historical archive",
                archive_row=bad,
            )

            print("PASS 8: NONCANONICAL ARCHIVE REJECTED")

            altered = deepcopy(request)

            altered["proposal_payload"]["execution"] = {
                "synthetic_fault": True,
            }

            bad = deepcopy(archive)

            bad["request_json"] = _canonical(
                altered
            ).decode("ascii")

            reject(
                "historical archive request mismatch",
                archive_row=bad,
            )

            print("PASS 9: ALTERED ARCHIVED REQUEST REJECTED")

            bad = deepcopy(archive)
            bad["request_json"] = chr(233)

            reject(
                "invalid historical archive encoding",
                archive_row=bad,
            )

            print("PASS 10: INVALID ARCHIVE ENCODING REJECTED")

            reject(
                "historical source coverage mismatch",
                history_rows=history[:-1],
            )

            print("PASS 11: MISSING HISTORY ROW REJECTED")

            bad = deepcopy(history)
            bad[0]["expected_json"] = "{}"

            reject(
                "historical source identity mismatch",
                history_rows=bad,
            )

            print("PASS 12: PREDECESSOR SUBSTITUTION REJECTED")

            bad = deepcopy(history)
            bad[0]["target_json"] = "{}"

            reject(
                "historical source identity mismatch",
                history_rows=bad,
            )

            print("PASS 13: TARGET SUBSTITUTION REJECTED")

            bad = deepcopy(history)
            bad[0]["sequence"] += 1

            reject(
                "historical source identity mismatch",
                history_rows=bad,
            )

            print("PASS 14: HISTORY SEQUENCE SUBSTITUTION REJECTED")

            bad = deepcopy(history)
            bad[0]["request_digest"] = "0" * 64

            reject(
                "historical source identity mismatch",
                history_rows=bad,
            )

            print("PASS 15: HISTORY DIGEST SUBSTITUTION REJECTED")

            bad = deepcopy(history)
            bad[0]["committed_at"] += 1

            reject(
                "historical source identity mismatch",
                history_rows=bad,
            )

            print("PASS 16: HISTORY TIMESTAMP SUBSTITUTION REJECTED")

            bad = deepcopy(history)
            bad[0]["source_id"] = "unexpected-observer"

            reject(
                "unexpected historical source",
                history_rows=bad,
            )

            print("PASS 17: UNKNOWN SOURCE REJECTED")

            bad = deepcopy(history)
            bad.append(deepcopy(history[0]))

            reject(
                "historical source coverage mismatch",
                history_rows=bad,
            )

            print("PASS 18: EXTRA HISTORY ROW REJECTED")

            bad = deepcopy(history)
            bad[1] = deepcopy(bad[0])

            reject(
                "unexpected historical source",
                history_rows=bad,
            )

            print("PASS 19: DUPLICATE HISTORY SOURCE REJECTED")

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch(
                "time.time",
                return_value=expired,
            ):

                assert commit() == receipt
                assert snapshot() == healthy

                print("PASS 20: EXPIRED EXACT RECEIPT RECOVERED")

                reject(
                    "historical canonical archive missing",
                    archive_row=None,
                )

                reject(
                    "historical source coverage mismatch",
                    history_rows=[],
                )

                print("PASS 21: EXPIRY DOES NOT BYPASS ARCHIVE CHECKS")

            # Durable reopen with all four records.

            store.db.close()
            store = SQLiteWitness(str(path))

            assert snapshot() == healthy
            assert commit() == receipt

            print("PASS 22: VERIFIED RECOVERY AFTER REOPEN")

            # Verify permanent state was never altered by faults.

            assert snapshot() == healthy

            assert store.m1_read_registry_state() == registry_target

            assert store.m1_read_circuit_breaker() == breaker_target

            assert not store.db.in_transaction

            print("PASS 23: ALL DURABLE STATE PRESERVED")

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            print("PASS 24: PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            with closing(
                sqlite3.connect(str(path))
            ) as reader:

                assert reader.execute(
                    "SELECT COUNT(*) FROM "
                    "m1_evidence_commit_requests"
                ).fetchone()[0] == 1

            print("PASS 25: SQLITE INTEGRITY VERIFIED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 26: TEMPORARY DATABASE REMOVED")

    print("PATCH 10E.7B ARCHIVE ACCEPTANCE: 26/26 PASS")


def test_m1_s2_global_historical_continuity(rig, tmp_path):
    from dataclasses import asdict
    from copy import deepcopy
    from unittest.mock import patch
    from contextlib import closing

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    def make_request(proposal):

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    with patch("time.time", return_value=NOW):

        first_envelopes = make_envelopes(rig)

        first = monitor.propose(
            rig["candidate"],
            first_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request1 = make_request(first)

        assert all(
            item["sequence"] == 1
            for item in request1["target"].values()
        )

        print("PASS 1: REAL SEQUENCE ONE PROPOSAL")

        next_snapshot = _snapshot()

        next_snapshot["chain"] = {
            "tip_height": 138,
            "tip_hash": "e" * 64,
            "anchor_height": 137,
            "anchor_hash": TIP,
        }

        next_snapshot["outpoint"]["confirmations"] = 7

        next_snapshot["reserve"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_snapshot["accounting"]["observed_tip_hash"] = (
            "e" * 64
        )

        second_envelopes = make_envelopes(
            rig,
            snapshot=next_snapshot,
            sequence=2,
            previous_by_source={
                item.source_id: item.digest
                for item in first_envelopes
            },
        )

        second = monitor.propose(
            rig["candidate"],
            second_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request2 = make_request(second)

        assert first.proposal_hash != second.proposal_hash

        assert all(
            item["sequence"] == 2
            for item in request2["target"].values()
        )

        assert request2["expected"] == request1["target"]

        assert len(request2["target"]) >= 2

        print("PASS 2: REAL SEQUENCE TWO AND PREDECESSOR LINKAGE")

        path = tmp_path / "global-history-verification.sqlite3"

        store = SQLiteWitness(str(path))

        def snapshot():

            return tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            )

        def verify():

            with store.lock:

                assert not store.db.in_transaction

                store.db.execute("BEGIN IMMEDIATE")

                try:

                    return store._m1_verify_global_evidence_history_locked()

                finally:

                    assert store.db.in_transaction
                    store.db.execute("ROLLBACK")

        def reject_state(state, message):

            before = snapshot()

            with patch.object(
                store,
                "m1_read_checkpoints",
                return_value=deepcopy(state),
            ):

                with pytest.raises(ContractError) as err:
                    verify()

                assert message in str(err.value)

            assert snapshot() == before
            assert not store.db.in_transaction

        try:

            # Empty database must be a valid empty history.

            assert verify() == {}

            print("PASS 3: EMPTY GLOBAL HISTORY VERIFIED")

            with pytest.raises(
                ContractError,
                match="active transaction required",
            ):

                store._m1_verify_global_evidence_history_locked()

            print("PASS 4: CALLER TRANSACTION REQUIRED")

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 5: SIGNED GOVERNANCE CONTROLS INITIALIZED")

            receipt1 = (
                store.m1_commit_control_bound_evidence_batch(
                    **request1
                )
            )

            assert verify() == request1["target"]

            print("PASS 6: GENESIS HISTORY RECONSTRUCTED")

            receipt2 = (
                store.m1_commit_control_bound_evidence_batch(
                    **request2
                )
            )

            assert receipt1 != receipt2

            assert verify() == request2["target"]

            print("PASS 7: TWO COMMIT GLOBAL HISTORY VERIFIED")

            healthy = snapshot()

            assert verify() == request2["target"]
            assert snapshot() == healthy

            print("PASS 8: GLOBAL VERIFICATION IS READ ONLY")

            sid = next(iter(request2["target"]))

            reject_state(
                request1["target"],
                "global checkpoint rollback detected",
            )

            print("PASS 9: GLOBAL POSITIVE ROLLBACK REJECTED")

            for source_id in request2["target"]:

                mixed = deepcopy(request2["target"])

                mixed[source_id] = deepcopy(
                    request1["target"][source_id]
                )

                reject_state(
                    mixed,
                    "global checkpoint rollback detected",
                )

            print("PASS 10: PARTIAL SOURCE ROLLBACK REJECTED")

            bad = deepcopy(request2["target"])
            bad[sid]["sequence"] += 1

            reject_state(
                bad,
                "unverified global checkpoint advancement",
            )

            print("PASS 11: UNVERIFIED ADVANCEMENT REJECTED")

            bad = deepcopy(request2["target"])
            del bad[sid]

            reject_state(
                bad,
                "global high water source coverage mismatch",
            )

            print("PASS 12: MISSING CURRENT SOURCE REJECTED")

            bad = deepcopy(request2["target"])

            bad["unexpected-observer"] = deepcopy(
                request2["target"][sid]
            )

            reject_state(
                bad,
                "global high water source coverage mismatch",
            )

            print("PASS 13: UNKNOWN CURRENT SOURCE REJECTED")

            for value in (0, -1, True, "2", None):

                bad = deepcopy(request2["target"])
                bad[sid]["sequence"] = value

                reject_state(
                    bad,
                    "invalid global high water sequence",
                )

            print("PASS 14: INVALID GLOBAL SEQUENCES REJECTED")

            for field in (
                "evidence_digest",
                "tip_hash",
                "proposal_hash",
            ):

                bad = deepcopy(request2["target"])

                bad[sid][field] = (
                    "0" * 64
                    if bad[sid][field] != "0" * 64
                    else "1" * 64
                )

                reject_state(
                    bad,
                    "global checkpoint identity mismatch",
                )

            print("PASS 15: GLOBAL DIGEST SUBSTITUTION REJECTED")

            bad = deepcopy(request2["target"])
            bad[sid]["tip_height"] += 1

            reject_state(
                bad,
                "global checkpoint identity mismatch",
            )

            print("PASS 16: GLOBAL TIP HEIGHT SUBSTITUTION REJECTED")

            # Proxy selected reads without mutating durable rows.

            class Rows:

                def __init__(self, value):
                    self.value = value

                def fetchall(self):
                    return self.value

            class ReadProxy:

                def __init__(
                    self,
                    connection,
                    table,
                    transform,
                ):

                    self.connection = connection
                    self.table = table
                    self.transform = transform

                def __getattr__(self, name):

                    return getattr(self.connection, name)

                def execute(self, sql, *args, **kwargs):

                    normalized = " ".join(
                        sql.upper().split()
                    )

                    cursor = self.connection.execute(
                        sql,
                        *args,
                        **kwargs,
                    )

                    if (
                        normalized.startswith("SELECT ")
                        and "FROM " + self.table.upper() + " "
                            in normalized + " "
                        and " WHERE " not in normalized
                    ):

                        rows = [
                            dict(row)
                            for row in cursor.fetchall()
                        ]

                        return Rows(self.transform(rows))

                    return cursor

            def reject_read(
                table,
                transform,
                message,
            ):

                before = snapshot()
                real_db = store.db

                proxy = ReadProxy(
                    real_db,
                    table,
                    transform,
                )

                with patch.object(store, "db", proxy):

                    with pytest.raises(ContractError) as err:
                        verify()

                    assert message in str(err.value)
                    assert not real_db.in_transaction

                assert snapshot() == before

            reject_read(
                "m1_evidence_commit_requests",
                lambda rows: rows[:-1],
                "global receipt archive coverage mismatch",
            )

            print("PASS 17: MISSING GLOBAL ARCHIVE REJECTED")

            reject_read(
                "m1_evidence_commit_receipts",
                lambda rows: rows[:-1],
                "global receipt archive coverage mismatch",
            )

            print("PASS 18: ORPHAN GLOBAL ARCHIVE REJECTED")

            reject_read(
                "m1_evidence_commit_history",
                lambda rows: rows[:-1],
                "global source history coverage mismatch",
            )

            print("PASS 19: INCOMPLETE GLOBAL HISTORY REJECTED")

            def add_orphan(rows):

                extra = deepcopy(rows[0])
                extra["source_id"] = "orphan-observer"

                return rows + [extra]

            reject_read(
                "m1_evidence_commit_history",
                add_orphan,
                "unbound global history row",
            )

            print("PASS 20: UNBOUND GLOBAL HISTORY REJECTED")

            reject_read(
                "m1_evidence_commit_history",
                lambda rows: rows + [deepcopy(rows[0])],
                "duplicate persisted history sequence",
            )

            print("PASS 21: DUPLICATE GLOBAL HISTORY REJECTED")

            def alter_receipt(rows):

                rows[0]["registry_revision"] += 1

                return rows

            reject_read(
                "m1_evidence_commit_receipts",
                alter_receipt,
                "global receipt metadata mismatch",
            )

            print("PASS 22: GLOBAL RECEIPT METADATA VERIFIED")

            # Real database fault injection.
            # Only the temporary test Witness is modified.

            with store.lock:

                store.db.execute("BEGIN IMMEDIATE")

                try:

                    for source_id, checkpoint in request1["target"].items():

                        result = store.db.execute(
                            "UPDATE m1_evidence_checkpoints "
                            "SET sequence=?, evidence_digest=?, "
                            "tip_height=?, tip_hash=?, proposal_hash=? "
                            "WHERE source_id=?",
                            (
                                checkpoint["sequence"],
                                checkpoint["evidence_digest"],
                                checkpoint["tip_height"],
                                checkpoint["tip_hash"],
                                checkpoint["proposal_hash"],
                                source_id,
                            ),
                        )

                        assert result.rowcount == 1

                    store.db.execute("COMMIT")

                except BaseException:

                    if store.db.in_transaction:
                        store.db.execute("ROLLBACK")

                    raise

            assert (
                store.m1_read_checkpoints()
                == request1["target"]
            )

            corrupted = snapshot()

            with pytest.raises(
                ContractError,
                match="global checkpoint rollback detected",
            ):

                verify()

            assert snapshot() == corrupted

            print("PASS 23: REAL ON DISK ROLLBACK REJECTED")

            store.db.close()
            store = SQLiteWitness(str(path))

            with pytest.raises(
                ContractError,
                match="global checkpoint rollback detected",
            ):

                verify()

            assert snapshot() == corrupted

            print("PASS 24: GLOBAL ROLLBACK REJECTION SURVIVES REOPEN")

            assert corrupted[1:] == healthy[1:]

            assert store.m1_read_registry_state() == registry_target

            assert store.m1_read_circuit_breaker() == breaker_target

            print("PASS 25: IMMUTABLE HISTORY AND CONTROLS PRESERVED")

            # The existing historical wrapper has not yet
            # been connected to the new global verifier.

            assert not store.db.in_transaction

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            for proposal in (first, second):

                assert proposal.payload["proposal_state"] == (
                    "proposed_only"
                )

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):

                    assert proposal.payload[field] is None

            print("PASS 26: PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            with closing(
                sqlite3.connect(str(path))
            ) as reader:

                assert reader.execute(
                    "SELECT COUNT(*) FROM "
                    "m1_evidence_commit_receipts"
                ).fetchone()[0] == 2

            print("PASS 27: SQLITE INTEGRITY VERIFIED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 28: TEMPORARY DATABASE REMOVED")

    print("PATCH 10E.8C GLOBAL HISTORY ACCEPTANCE: 28/28 PASS")


def test_m1_s2_global_history_boundary_acceptance(rig, tmp_path):
    from dataclasses import asdict
    from unittest.mock import patch
    from copy import deepcopy
    from contextlib import closing

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    def make_request(proposal):

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    with patch("time.time", return_value=NOW):

        requests = []
        proposals = []

        previous_envelopes = None
        previous_tip = None

        for sequence in (1, 2, 3):

            evidence_snapshot = _snapshot()

            if sequence > 1:

                new_tip = (
                    "e" * 64
                    if sequence == 2
                    else "d" * 64
                )

                evidence_snapshot["chain"] = {
                    "tip_height": 136 + sequence,
                    "tip_hash": new_tip,
                    "anchor_height": 135 + sequence,
                    "anchor_hash": previous_tip,
                }

                evidence_snapshot["outpoint"][
                    "confirmations"
                ] = 5 + sequence

                evidence_snapshot["reserve"][
                    "observed_tip_hash"
                ] = new_tip

                evidence_snapshot["accounting"][
                    "observed_tip_hash"
                ] = new_tip

            envelopes = make_envelopes(
                rig,
                snapshot=evidence_snapshot,
                sequence=sequence,
                previous_by_source=(
                    None
                    if previous_envelopes is None
                    else {
                        item.source_id: item.digest
                        for item in previous_envelopes
                    }
                ),
            )

            proposal = monitor.propose(
                rig["candidate"],
                envelopes,
                circuit_breaker=breaker,
                now=NOW,
            )

            request = make_request(proposal)

            assert all(
                item["sequence"] == sequence
                for item in request["target"].values()
            )

            if requests:

                assert (
                    request["expected"]
                    == requests[-1]["target"]
                )

            requests.append(request)
            proposals.append(proposal)

            previous_envelopes = envelopes

            previous_tip = evidence_snapshot[
                "chain"
            ]["tip_hash"]

        assert len({
            proposal.proposal_hash
            for proposal in proposals
        }) == 3

        print("PASS 1: THREE REAL COORDINATOR PROPOSALS")

        print("PASS 2: EXACT THREE SEQUENCE PREDECESSOR LINKAGE")

        path = tmp_path / "global-history-boundaries.sqlite3"

        store = SQLiteWitness(str(path))

        def snapshot():

            return tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            )

        def verify():

            with store.lock:

                assert not store.db.in_transaction

                store.db.execute("BEGIN IMMEDIATE")

                try:

                    return store._m1_verify_global_evidence_history_locked()

                finally:

                    assert store.db.in_transaction

                    store.db.execute("ROLLBACK")

        class Rows:

            def __init__(self, value):
                self.value = value

            def fetchall(self):
                return self.value

        class HistoryView:

            def __init__(
                self,
                connection,
                hidden_proposals,
            ):

                self.connection = connection

                self.hidden = set(hidden_proposals)

            def __getattr__(self, name):

                return getattr(self.connection, name)

            def execute(self, sql, *args, **kwargs):

                normalized = " ".join(
                    sql.upper().split()
                )

                cursor = self.connection.execute(
                    sql,
                    *args,
                    **kwargs,
                )

                history_scan = any(
                    "FROM " + table.upper() + " "
                    in normalized + " "
                    for table in tables[1:]
                )

                if (
                    normalized.startswith("SELECT ")
                    and history_scan
                    and " WHERE " not in normalized
                ):

                    rows = [
                        dict(row)
                        for row in cursor.fetchall()
                    ]

                    return Rows([
                        row
                        for row in rows
                        if row["proposal_hash"]
                        not in self.hidden
                    ])

                return cursor

        def reject_hidden(proposal_hash, message):

            before = snapshot()

            real_db = store.db

            proxy = HistoryView(
                real_db,
                {proposal_hash},
            )

            with patch.object(store, "db", proxy):

                with pytest.raises(ContractError) as err:

                    verify()

                assert message in str(err.value)

                assert not real_db.in_transaction

            assert snapshot() == before

        try:

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            print("PASS 3: SIGNED CONTROLS INITIALIZED")

            receipts = []

            for request in requests:

                receipt = (
                    store.m1_commit_control_bound_evidence_batch(
                        **request
                    )
                )

                receipts.append(receipt)

                assert verify() == request["target"]

            assert len(receipts) == 3

            print("PASS 4: THREE ATOMIC COMMITS VERIFIED")

            healthy = snapshot()

            assert len(healthy[1]) == 3
            assert len(healthy[2]) == 3

            assert len(healthy[3]) == sum(
                len(request["target"])
                for request in requests
            )

            print("PASS 5: COMPLETE THREE COMMIT HISTORY")

            reject_hidden(
                proposals[0].proposal_hash,
                "global history genesis missing",
            )

            print("PASS 6: MISSING GENESIS REJECTED")

            reject_hidden(
                proposals[1].proposal_hash,
                "global history sequence gap",
            )

            print("PASS 7: MISSING INTERMEDIATE COMMIT REJECTED")

            reject_hidden(
                proposals[2].proposal_hash,
                "unverified global checkpoint advancement",
            )

            print("PASS 8: MISSING FINAL COMMIT REJECTED")

            # A complete source head must not be accepted
            # when its sequence has been rolled back.

            for old_request in requests[:-1]:

                with patch.object(
                    store,
                    "m1_read_checkpoints",
                    return_value=deepcopy(
                        old_request["target"]
                    ),
                ):

                    with pytest.raises(
                        ContractError,
                        match="global checkpoint rollback detected",
                    ):

                        verify()

                assert snapshot() == healthy

            print("PASS 9: BOTH OLDER GLOBAL HEADS REJECTED")

            # Valid historical verification remains possible
            # after expiration. It is not new authorization.

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch(
                "time.time",
                return_value=expired,
            ):

                assert verify() == requests[-1]["target"]

                reject_hidden(
                    proposals[1].proposal_hash,
                    "global history sequence gap",
                )

            print("PASS 10: EXPIRY DOES NOT BYPASS CONTINUITY")

            assert snapshot() == healthy

            store.db.close()
            store = SQLiteWitness(str(path))

            assert verify() == requests[-1]["target"]

            assert snapshot() == healthy

            print("PASS 11: THREE COMMIT HISTORY SURVIVES REOPEN")

            assert (
                store.m1_read_registry_state()
                == registry_target
            )

            assert (
                store.m1_read_circuit_breaker()
                == breaker_target
            )

            assert not store.db.in_transaction

            print("PASS 12: DURABLE STATE AND CONTROLS PRESERVED")

            for proposal in proposals:

                assert proposal.payload["proposal_state"] == (
                    "proposed_only"
                )

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):

                    assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            print("PASS 13: PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            with closing(
                sqlite3.connect(str(path))
            ) as reader:

                assert reader.execute(
                    "SELECT COUNT(*) FROM "
                    "m1_evidence_commit_receipts"
                ).fetchone()[0] == 3

            print("PASS 14: SQLITE INTEGRITY VERIFIED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

    path.unlink()

    assert not path.exists()

    print("PASS 15: TEMPORARY DATABASE REMOVED")

    print("PATCH 10E.8E CONTINUITY BOUNDARIES: 15/15 PASS")


def test_m1_s2_commit_dependency_graph():
    from copy import deepcopy

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    # Do not initialize SQLite or open any database.
    witness = object.__new__(SQLiteWitness)

    assert not hasattr(witness, "db")

    verify = witness._m1_verify_commit_dependencies

    A = "a" * 64
    B = "b" * 64
    C = "c" * 64
    D = "d" * 64
    E = "e" * 64
    F = "f" * 64

    checks = []

    def accept(label, known, dependencies):

        before_known = deepcopy(known)
        before_dependencies = deepcopy(dependencies)

        assert verify(known, dependencies) is None

        assert known == before_known
        assert dependencies == before_dependencies

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def reject(label, known, dependencies, message):

        before_known = deepcopy(known)
        before_dependencies = deepcopy(dependencies)

        with pytest.raises(ContractError) as err:

            verify(known, dependencies)

        assert message in str(err.value)

        assert known == before_known
        assert dependencies == before_dependencies

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    # 1. Empty graph.

    accept(
        "EMPTY GRAPH ACCEPTED",
        set(),
        {},
    )

    # 2. Single genesis.

    accept(
        "SINGLE GENESIS ACCEPTED",
        {A},
        {A: set()},
    )

    # 3. Linear dependencies.

    accept(
        "LINEAR HISTORY ACCEPTED",
        {A, B, C},
        {
            A: set(),
            B: {A},
            C: {B},
        },
    )

    # 4. Independent histories.

    accept(
        "INDEPENDENT HISTORIES ACCEPTED",
        {A, B, C, D},
        {
            A: set(),
            B: {A},
            C: set(),
            D: {C},
        },
    )

    # 5. Diamond graph.

    accept(
        "DIAMOND GRAPH ACCEPTED",
        {A, B, C, D},
        {
            A: set(),
            B: {A},
            C: {A},
            D: {B, C},
        },
    )

    # 6. Multiple independent predecessors.

    accept(
        "MULTIPLE PREDECESSORS ACCEPTED",
        {A, B, C, D},
        {
            A: set(),
            B: set(),
            C: set(),
            D: {A, B, C},
        },
    )

    # 7. Missing predecessor receipt.

    reject(
        "MISSING PREDECESSOR REJECTED",
        {A, B},
        {
            A: set(),
            B: {F},
        },
        "missing global predecessor receipt",
    )

    # 8. Missing dependency entry.

    reject(
        "MISSING DEPENDENCY ENTRY REJECTED",
        {A, B},
        {
            A: set(),
        },
        "global dependency coverage mismatch",
    )

    # 9. Unexpected dependency entry.

    reject(
        "UNKNOWN DEPENDENCY ENTRY REJECTED",
        {A},
        {
            A: set(),
            B: set(),
        },
        "global dependency coverage mismatch",
    )

    # 10. Self-reference.

    reject(
        "SELF REFERENCE REJECTED",
        {A},
        {
            A: {A},
        },
        "global atomic commit dependency cycle",
    )

    # 11. Two-node cycle.

    reject(
        "TWO COMMIT CYCLE REJECTED",
        {A, B},
        {
            A: {B},
            B: {A},
        },
        "global atomic commit dependency cycle",
    )

    # 12. Three-node cycle.

    reject(
        "THREE COMMIT CYCLE REJECTED",
        {A, B, C},
        {
            A: {C},
            B: {A},
            C: {B},
        },
        "global atomic commit dependency cycle",
    )

    # 13. Disconnected cyclic component.

    reject(
        "DISCONNECTED CYCLE REJECTED",
        {A, B, C, D},
        {
            A: set(),
            B: {A},
            C: {D},
            D: {C},
        },
        "global atomic commit dependency cycle",
    )

    # 14. Cycle downstream of a valid genesis.

    reject(
        "DOWNSTREAM CYCLE REJECTED",
        {A, B, C, D},
        {
            A: set(),
            B: {A, C},
            C: {B},
            D: {C},
        },
        "global atomic commit dependency cycle",
    )

    # 15. Invalid proposal identities.

    for invalid in (
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "A" * 64,
        123,
        None,
    ):

        known = {invalid}
        dependencies = {invalid: set()}

        with pytest.raises(
            ContractError,
            match="invalid dependency proposal identity",
        ):

            verify(known, dependencies)

    checks.append("INVALID PROPOSAL HASHES REJECTED")

    print("PASS 15: INVALID PROPOSAL HASHES REJECTED")

    # 16. Invalid predecessor identities.

    for invalid in (
        "",
        "a" * 63,
        "g" * 64,
        "A" * 64,
        123,
        None,
    ):

        with pytest.raises(
            ContractError,
            match="invalid dependency predecessor identity",
        ):

            verify(
                {A},
                {A: {invalid}},
            )

    checks.append("INVALID PREDECESSOR HASHES REJECTED")

    print("PASS 16: INVALID PREDECESSOR HASHES REJECTED")

    # 17. Invalid dependency containers.

    for invalid in (
        [],
        (),
        {},
        None,
        A,
        frozenset(),
    ):

        with pytest.raises(
            ContractError,
            match="invalid dependency parent set",
        ):

            verify(
                {A},
                {A: invalid},
            )

    checks.append("INVALID PARENT CONTAINERS REJECTED")

    print("PASS 17: INVALID PARENT CONTAINERS REJECTED")

    # 18. Complex acyclic graph.

    accept(
        "COMPLEX ACYCLIC GRAPH ACCEPTED",
        {A, B, C, D, E, F},
        {
            A: set(),
            B: set(),
            C: {A},
            D: {A, B},
            E: {C, D},
            F: {B, E},
        },
    )

    # 19. Long history must not require recursion.

    nodes = [
        format(index, "064x")
        for index in range(1, 2001)
    ]

    dependencies = {
        node: (
            set()
            if index == 0
            else {nodes[index - 1]}
        )
        for index, node in enumerate(nodes)
    }

    accept(
        "2000 NODE LINEAR HISTORY ACCEPTED",
        set(nodes),
        dependencies,
    )

    # 20. Long graph with cyclic dependency.

    cyclic = deepcopy(dependencies)
    cyclic[nodes[0]] = {nodes[-1]}

    reject(
        "2000 NODE CYCLE REJECTED",
        set(nodes),
        cyclic,
        "global atomic commit dependency cycle",
    )

    # 21. Verification remains deterministic on replay.

    accept(
        "REPEATED VALID GRAPH VERIFICATION",
        {A, B, C, D},
        {
            D: {B, C},
            C: {A},
            B: {A},
            A: set(),
        },
    )

    # 22. No database or execution state created.

    assert not hasattr(witness, "db")
    assert not hasattr(witness, "path")

    checks.append("NO DATABASE INITIALIZED")

    print("PASS 22: NO DATABASE INITIALIZED")

    assert len(checks) == 22

    print("PATCH 10E.8H DEPENDENCY ACCEPTANCE: 22/22 PASS")


def test_m1_s2_durable_archive_corruption(rig, tmp_path):
    from dataclasses import asdict
    from contextlib import closing
    from unittest.mock import patch
    import sqlite3

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry

    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)
    envelopes = make_envelopes(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    paths = []
    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def snapshot(store):

        return tuple(
            tuple(
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM " + table
                    + " ORDER BY rowid"
                ).fetchall()
            )
            for table in tables
        )

    def verify(store):

        with store.lock:

            assert not store.db.in_transaction

            store.db.execute("BEGIN IMMEDIATE")

            try:

                return (
                    store._m1_verify_global_evidence_history_locked()
                )

            finally:

                assert store.db.in_transaction
                store.db.execute("ROLLBACK")

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        assert len(target) >= 2

        passed("REAL SIGNED COORDINATOR PROPOSAL")

        original = tmp_path / "healthy-archive.sqlite3"

        paths.append(original)

        store = SQLiteWitness(str(original))

        try:

            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            receipt = (
                store.m1_commit_control_bound_evidence_batch(
                    **request
                )
            )

            assert verify(store) == target

            healthy = snapshot(store)

            passed("HEALTHY FOUR COMPONENT HISTORY VERIFIED")

            assert (
                store.m1_commit_control_bound_evidence_batch(
                    **request
                )
                == receipt
            )

            assert snapshot(store) == healthy

            passed("HEALTHY HISTORICAL RECOVERY VERIFIED")

            sid = next(iter(target))

            cases = (
                (
                    "missing-archive",
                    "m1_evidence_commit_request_no_delete",
                    "DELETE FROM m1_evidence_commit_requests "
                    "WHERE proposal_hash=?",
                    (proposal.proposal_hash,),
                    "global receipt archive coverage mismatch",
                ),
                (
                    "noncanonical-archive",
                    "m1_evidence_commit_request_no_update",
                    "UPDATE m1_evidence_commit_requests "
                    "SET request_json=request_json || ' ' "
                    "WHERE proposal_hash=?",
                    (proposal.proposal_hash,),
                    "noncanonical global archive",
                ),
                (
                    "missing-history",
                    "m1_evidence_commit_history_no_delete",
                    "DELETE FROM m1_evidence_commit_history "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, proposal.proposal_hash),
                    "historical source coverage mismatch",
                ),
                (
                    "altered-predecessor",
                    "m1_evidence_commit_history_no_update",
                    "UPDATE m1_evidence_commit_history "
                    "SET expected_json='{}' "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, proposal.proposal_hash),
                    "historical source identity mismatch",
                ),
                (
                    "altered-target",
                    "m1_evidence_commit_history_no_update",
                    "UPDATE m1_evidence_commit_history "
                    "SET target_json='{}' "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, proposal.proposal_hash),
                    "historical source identity mismatch",
                ),
                (
                    "altered-receipt",
                    "m1_evidence_commit_receipt_no_update",
                    "UPDATE m1_evidence_commit_receipts "
                    "SET registry_revision=registry_revision+1 "
                    "WHERE proposal_hash=?",
                    (proposal.proposal_hash,),
                    "global receipt metadata mismatch",
                ),
            )

            for label, trigger, sql, params, message in cases:

                # Fault injection is restricted to a fresh copy
                # inside pytest's temporary directory.

                damaged = tmp_path / (label + ".sqlite3")

                assert damaged.resolve().parent == (
                    tmp_path.resolve()
                )

                assert damaged.resolve() != original.resolve()

                assert not damaged.exists()

                paths.append(damaged)

                with closing(
                    sqlite3.connect(str(damaged))
                ) as copy_db:

                    store.db.backup(copy_db)

                    copy_db.commit()

                # Only this disposable copy is altered.
                # Simulate privileged storage corruption.

                with closing(
                    sqlite3.connect(
                        str(damaged),
                        isolation_level=None,
                    )
                ) as fault_db:

                    fault_db.execute("BEGIN IMMEDIATE")

                    try:

                        fault_db.execute(
                            "DROP TRIGGER " + trigger
                        )

                        result = fault_db.execute(
                            sql,
                            params,
                        )

                        assert result.rowcount == 1

                        fault_db.execute("COMMIT")

                    except BaseException:

                        if fault_db.in_transaction:
                            fault_db.execute("ROLLBACK")

                        raise

                    assert fault_db.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()[0] == "ok"

                # Reopen through the actual Witness constructor.
                # The constructor restores the missing trigger.

                damaged_store = SQLiteWitness(str(damaged))

                try:

                    restored_trigger = damaged_store.db.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='trigger' AND name=?",
                        (trigger,),
                    ).fetchone()

                    assert restored_trigger is not None

                    corrupted = snapshot(damaged_store)

                    assert corrupted != healthy

                    with pytest.raises(
                        ContractError
                    ) as err:

                        verify(damaged_store)

                    assert message in str(err.value)

                    assert not damaged_store.db.in_transaction

                    assert (
                        snapshot(damaged_store)
                        == corrupted
                    )

                    assert (
                        damaged_store.m1_read_registry_state()
                        == registry_target
                    )

                    assert (
                        damaged_store.m1_read_circuit_breaker()
                        == breaker_target
                    )

                    assert damaged_store.db.execute(
                        "SELECT COUNT(*) FROM witness_state"
                    ).fetchone()[0] == 0

                    passed(
                        label.upper()
                        + " DURABLE CORRUPTION REJECTED"
                    )

                    # Expiration must not bypass global checks.

                    with patch(
                        "time.time",
                        return_value=max(
                            registry.expires_at,
                            breaker.expires_at,
                        ) + 1,
                    ):

                        with pytest.raises(
                            ContractError
                        ) as expired_err:

                            verify(damaged_store)

                        assert (
                            message
                            in str(expired_err.value)
                        )

                    assert (
                        snapshot(damaged_store)
                        == corrupted
                    )

                    assert not damaged_store.db.in_transaction

                    passed(
                        label.upper()
                        + " REJECTED AFTER EXPIRATION"
                    )

                finally:

                    if damaged_store.db.in_transaction:

                        damaged_store.db.execute(
                            "ROLLBACK"
                        )

                    damaged_store.db.close()

                # The healthy source database must not change.

                assert snapshot(store) == healthy

            passed("HEALTHY ORIGINAL DATABASE PRESERVED")

            assert verify(store) == target

            assert (
                store.m1_commit_control_bound_evidence_batch(
                    **request
                )
                == receipt
            )

            passed("HEALTHY RECOVERY STILL AVAILABLE")

            assert store.m1_read_registry_state() == registry_target

            assert store.m1_read_circuit_breaker() == breaker_target

            passed("GOVERNANCE CONTROLS PRESERVED")

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("ORIGINAL SQLITE INTEGRITY VERIFIED")

        finally:

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

    assert len(paths) == 7

    for path in paths:

        assert path.resolve().parent == tmp_path.resolve()

        path.unlink()

        assert not path.exists()

    passed("ALL SEVEN TEMPORARY DATABASES REMOVED")

    assert len(checks) == 21

    print("PATCH 10E.8J DURABLE CORRUPTION ACCEPTANCE: 21/21 PASS")


def test_m1_s2_fresh_global_commit_integration(rig, tmp_path):
    from dataclasses import asdict
    from copy import deepcopy
    from unittest.mock import patch
    from contextlib import closing
    import sqlite3

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry
    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []
    paths = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def snapshot(store):
        return tuple(
            tuple(
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM " + table
                    + " ORDER BY rowid"
                ).fetchall()
            )
            for table in tables
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    def initialize(store):
        assert store.m1_compare_and_set_signed_registry(
            None,
            registry_target,
            signed_manifest=manifest,
            **root_config,
        ) is True

        assert store.m1_compare_and_set_signed_circuit_breaker(
            None,
            breaker_target,
            signed_manifest=manifest,
            **root_config,
        ) is True

    def make_request(proposal):
        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    def commit(store, request):
        return store.m1_commit_control_bound_evidence_batch(
            **request
        )

    def counts(store):
        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def reject_unchanged(store, request, message):
        before = snapshot(store)

        with pytest.raises(ContractError) as err:
            commit(store, request)

        assert message in str(err.value)
        assert snapshot(store) == before
        assert not store.db.in_transaction

    with patch("time.time", return_value=NOW):

        first_envelopes = make_envelopes(rig)

        first = monitor.propose(
            rig["candidate"],
            first_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request1 = make_request(first)

        next_snapshot = _snapshot()

        next_snapshot["chain"] = {
            "tip_height": 138,
            "tip_hash": "e" * 64,
            "anchor_height": 137,
            "anchor_hash": TIP,
        }

        next_snapshot["outpoint"]["confirmations"] = 7

        next_snapshot["reserve"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_snapshot["accounting"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_envelopes = make_envelopes(
            rig,
            snapshot=next_snapshot,
            sequence=2,
            previous_by_source={
                item.source_id: item.digest
                for item in first_envelopes
            },
        )

        second = monitor.propose(
            rig["candidate"],
            next_envelopes,
            circuit_breaker=breaker,
            now=NOW,
        )

        request2 = make_request(second)

        assert request2["expected"] == request1["target"]
        assert first.proposal_hash != second.proposal_hash

        n = len(request1["target"])
        assert n >= 2

        passed("TWO REAL SIGNED COORDINATOR PROPOSALS")

        path = tmp_path / "fresh-global-integration.sqlite3"
        paths.append(path)

        store = SQLiteWitness(str(path))

        try:
            initialize(store)

            passed("SIGNED GOVERNANCE CONTROLS INITIALIZED")

            original_verify = (
                store._m1_verify_global_evidence_history_locked
            )

            original_controls = (
                store._m1_verify_evidence_commit_controls_locked
            )

            events = []

            def observed_verify():
                assert store.db.in_transaction

                events.append(
                    ("global", counts(store))
                )

                return original_verify()

            def observed_controls(**kwargs):
                assert store.db.in_transaction

                events.append(
                    ("controls", counts(store))
                )

                return original_controls(**kwargs)

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=observed_verify,
            ), patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                side_effect=observed_controls,
            ):
                receipt1 = commit(store, request1)

            assert events == [
                ("global", (0, 0, 0, 0)),
                ("controls", (0, 0, 0, 0)),
                ("global", (n, 1, 1, n)),
            ]

            passed("EXACT TWO GATE AND GOVERNANCE ORDER VERIFIED")

            assert counts(store) == (n, 1, 1, n)
            assert store.m1_read_checkpoints() == request1["target"]

            passed("FIRST FOUR COMPONENT ATOMIC COMMIT VERIFIED")

            baseline = snapshot(store)

            # Gate 1 must reject before governance or CAS.

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=ContractError(
                    "TEST_GATE_ONE",
                    "synthetic global precommit rejection",
                ),
            ) as gate, patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                wraps=original_controls,
            ) as controls, patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                wraps=store._m1_compare_and_advance_batch_locked,
            ) as cas:

                reject_unchanged(
                    store,
                    request2,
                    "synthetic global precommit rejection",
                )

                assert gate.call_count == 1
                assert controls.call_count == 0
                assert cas.call_count == 0

            passed("GATE ONE REJECTION PREVENTS GOVERNANCE AND CAS")

            # Gate 2 failure must roll back all four components.

            observed = []

            def fail_second_gate():
                assert store.db.in_transaction

                observed.append(counts(store))

                if len(observed) == 2:
                    raise ContractError(
                        "TEST_GATE_TWO",
                        "synthetic global postwrite rejection",
                    )

                return original_verify()

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=fail_second_gate,
            ):
                reject_unchanged(
                    store,
                    request2,
                    "synthetic global postwrite rejection",
                )

            assert observed == [
                (n, 1, 1, n),
                (n, 2, 2, 2 * n),
            ]

            assert snapshot(store) == baseline

            passed("GATE TWO FAILURE ROLLS BACK ALL FOUR COMPONENTS")

            # Reject an inconsistent returned global head.

            observed.clear()

            def wrong_final_head():
                assert store.db.in_transaction

                heads = original_verify()
                observed.append(counts(store))

                if len(observed) == 2:
                    heads = deepcopy(heads)
                    sid = next(iter(heads))
                    heads[sid]["tip_hash"] = "0" * 64

                return heads

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=wrong_final_head,
            ):
                reject_unchanged(
                    store,
                    request2,
                    "global staged head identity mismatch",
                )

            assert len(observed) == 2

            passed("INCORRECT STAGED GLOBAL HEAD REJECTED")

            # Actual staged database mutation, followed by
            # the real global verifier and transaction rollback.

            observed.clear()

            def corrupt_staged_checkpoint():
                assert store.db.in_transaction

                observed.append(counts(store))

                if len(observed) == 2:
                    sid = next(iter(request2["target"]))

                    result = store.db.execute(
                        "UPDATE m1_evidence_checkpoints "
                        "SET sequence=sequence-1 "
                        "WHERE source_id=?",
                        (sid,),
                    )

                    assert result.rowcount == 1

                return original_verify()

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=corrupt_staged_checkpoint,
            ):
                reject_unchanged(
                    store,
                    request2,
                    "global checkpoint rollback detected",
                )

            assert len(observed) == 2

            passed("REAL STAGED CHECKPOINT CORRUPTION ROLLED BACK")

            # Expiration during the final verification window.

            deadline = min(
                registry.expires_at,
                breaker.expires_at,
            )

            clock_observations = []

            def controlled_clock():
                if counts(store)[1] == 2:
                    clock_observations.append(True)
                    return deadline + 1

                return NOW

            with patch(
                "time.time",
                side_effect=controlled_clock,
            ):
                reject_unchanged(
                    store,
                    request2,
                    "expired before commit",
                )

            assert clock_observations

            passed("FINAL EXPIRATION AFTER STAGING ROLLS BACK")

            assert snapshot(store) == baseline
            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target

            passed("ALL FAILED COMMITS PRESERVE DURABLE BASELINE")

            # Real durable corruption on disposable copies.
            # The healthy test database is never modified.

            sid = next(iter(request1["target"]))

            cases = (
                (
                    "missing-archive",
                    "m1_evidence_commit_request_no_delete",
                    "DELETE FROM m1_evidence_commit_requests "
                    "WHERE proposal_hash=?",
                    (first.proposal_hash,),
                    "global receipt archive coverage mismatch",
                ),
                (
                    "missing-history",
                    "m1_evidence_commit_history_no_delete",
                    "DELETE FROM m1_evidence_commit_history "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, first.proposal_hash),
                    "historical source coverage mismatch",
                ),
                (
                    "altered-receipt",
                    "m1_evidence_commit_receipt_no_update",
                    "UPDATE m1_evidence_commit_receipts "
                    "SET registry_revision=registry_revision+1 "
                    "WHERE proposal_hash=?",
                    (first.proposal_hash,),
                    "global receipt metadata mismatch",
                ),
                (
                    "unverified-advancement",
                    None,
                    "UPDATE m1_evidence_checkpoints "
                    "SET sequence=sequence+1 WHERE source_id=?",
                    (sid,),
                    "unverified global checkpoint advancement",
                ),
                (
                    "missing-checkpoint",
                    None,
                    "DELETE FROM m1_evidence_checkpoints "
                    "WHERE source_id=?",
                    (sid,),
                    "global high water source coverage mismatch",
                ),
            )

            for label, trigger, sql, params, message in cases:

                damaged = tmp_path / (label + ".sqlite3")

                assert damaged.resolve().parent == (
                    tmp_path.resolve()
                )

                assert damaged.resolve() != path.resolve()
                assert not damaged.exists()

                paths.append(damaged)

                with closing(
                    sqlite3.connect(str(damaged))
                ) as copy_db:
                    store.db.backup(copy_db)
                    copy_db.commit()

                with closing(
                    sqlite3.connect(
                        str(damaged),
                        isolation_level=None,
                    )
                ) as fault_db:

                    fault_db.execute("BEGIN IMMEDIATE")

                    if trigger is not None:
                        fault_db.execute(
                            "DROP TRIGGER " + trigger
                        )

                    result = fault_db.execute(sql, params)
                    assert result.rowcount == 1

                    fault_db.execute("COMMIT")

                damaged_store = SQLiteWitness(str(damaged))

                try:
                    with patch.object(
                        damaged_store,
                        "_m1_verify_evidence_commit_controls_locked",
                        wraps=(
                            damaged_store
                            ._m1_verify_evidence_commit_controls_locked
                        ),
                    ) as controls:

                        reject_unchanged(
                            damaged_store,
                            request2,
                            message,
                        )

                        assert controls.call_count == 0

                    assert (
                        damaged_store.m1_read_registry_state()
                        == registry_target
                    )

                    assert (
                        damaged_store.m1_read_circuit_breaker()
                        == breaker_target
                    )

                    passed(
                        label.upper()
                        + " BLOCKS FRESH COMMIT"
                    )

                finally:
                    close(damaged_store)

                assert snapshot(store) == baseline

            passed("HEALTHY ORIGINAL HISTORY PRESERVED")

            # A legacy checkpoint cannot gain a receipt.

            legacy_path = tmp_path / "legacy.sqlite3"
            paths.append(legacy_path)

            legacy = SQLiteWitness(str(legacy_path))

            try:
                initialize(legacy)

                assert legacy.m1_compare_and_advance_batch(
                    request1["expected"],
                    request1["target"],
                    proposal_hash=first.proposal_hash,
                ) is True

                reject_unchanged(
                    legacy,
                    request1,
                    "global high water source coverage mismatch",
                )

                reject_unchanged(
                    legacy,
                    request2,
                    "global high water source coverage mismatch",
                )

                assert counts(legacy) == (n, 0, 0, 0)

                passed("LEGACY RETROFIT AND EXTENSION REJECTED")

            finally:
                close(legacy)

            # Healthy second commit after all failed attempts.

            events.clear()

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                side_effect=observed_verify,
            ), patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                side_effect=observed_controls,
            ):
                receipt2 = commit(store, request2)

            assert events == [
                ("global", (n, 1, 1, n)),
                ("controls", (n, 1, 1, n)),
                ("global", (n, 2, 2, 2 * n)),
            ]

            assert receipt1 != receipt2

            passed("SECOND VALID COMMIT PASSES BOTH GLOBAL GATES")

            assert counts(store) == (n, 2, 2, 2 * n)
            assert store.m1_read_checkpoints() == request2["target"]

            healthy = snapshot(store)

            passed("EXACT TWO COMMIT DURABLE STATE VERIFIED")

            # Historical recovery requires one global gate
            # per valid request and performs no fresh CAS.

            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                wraps=original_verify,
            ) as gate, patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                wraps=original_controls,
            ) as controls, patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                wraps=store._m1_compare_and_advance_batch_locked,
            ) as cas:

                assert commit(store, request2) == receipt2
                assert gate.call_count == 1
                assert snapshot(store) == healthy

                assert commit(store, request1) == receipt1
                assert gate.call_count == 2
                assert snapshot(store) == healthy

                assert controls.call_count == 0
                assert cas.call_count == 0
                assert not store.db.in_transaction

            passed("BOTH HISTORICAL RECEIPTS REQUIRE GLOBAL VERIFICATION")

            # Positive rollback with both receipts intact.

            rolled_path = tmp_path / "positive-rollback.sqlite3"
            paths.append(rolled_path)

            with closing(
                sqlite3.connect(str(rolled_path))
            ) as copy_db:
                store.db.backup(copy_db)
                copy_db.commit()

            with closing(
                sqlite3.connect(str(rolled_path))
            ) as fault_db:

                for source_id, checkpoint in request1["target"].items():

                    result = fault_db.execute(
                        "UPDATE m1_evidence_checkpoints "
                        "SET sequence=?, evidence_digest=?, "
                        "tip_height=?, tip_hash=?, proposal_hash=? "
                        "WHERE source_id=?",
                        (
                            checkpoint["sequence"],
                            checkpoint["evidence_digest"],
                            checkpoint["tip_height"],
                            checkpoint["tip_hash"],
                            checkpoint["proposal_hash"],
                            source_id,
                        ),
                    )

                    assert result.rowcount == 1

                fault_db.commit()

            # Verify both direct global rejection and
            # mandatory historical wrapper rejection.

            rolled = SQLiteWitness(str(rolled_path))

            try:
                assert counts(rolled) == (n, 2, 2, 2 * n)

                before = snapshot(rolled)

                with rolled.lock:
                    rolled.db.execute("BEGIN IMMEDIATE")

                    try:
                        with pytest.raises(
                            ContractError,
                            match="global checkpoint rollback detected",
                        ):
                            rolled._m1_verify_global_evidence_history_locked()

                    finally:
                        rolled.db.execute("ROLLBACK")

                assert snapshot(rolled) == before

                for historical_request in (request1, request2):

                    reject_unchanged(
                        rolled,
                        historical_request,
                        "global checkpoint rollback detected",
                    )

                assert snapshot(rolled) == before

                passed("DURABLE ROLLBACK BLOCKS BOTH HISTORICAL RECEIPTS")

            finally:
                close(rolled)

            assert snapshot(store) == healthy

            close(store)
            store = SQLiteWitness(str(path))

            assert snapshot(store) == healthy
            assert commit(store, request2) == receipt2
            assert commit(store, request1) == receipt1
            assert snapshot(store) == healthy
            assert not store.db.in_transaction

            passed("DURABLE REOPEN AND BOTH RECEIPTS RECOVERED")

            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target

            passed("GOVERNANCE CONTROLS PRESERVED")

            for proposal in (first, second):

                assert proposal.payload["proposal_state"] == (
                    "proposed_only"
                )

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):
                    assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("SQLITE INTEGRITY AND TRANSACTION STATE VERIFIED")

        finally:
            close(store)

    for path in paths:
        assert path.resolve().parent == tmp_path.resolve()
        path.unlink()
        assert not path.exists()

    passed("ALL TEMPORARY DATABASES REMOVED")

    assert len(checks) == 26

    print("PATCH 10E.9C FRESH GLOBAL INTEGRATION: 26/26 PASS")


def test_m1_s2_historical_cross_commit_corruption(rig, tmp_path):
    from dataclasses import asdict
    from contextlib import closing
    from unittest.mock import patch
    import sqlite3

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry
    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []
    paths = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def snapshot(store):
        return tuple(
            tuple(
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM " + table
                    + " ORDER BY rowid"
                ).fetchall()
            )
            for table in tables
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    def make_request(proposal):
        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    def commit(store, request):
        return store.m1_commit_control_bound_evidence_batch(
            **request
        )

    with patch("time.time", return_value=NOW):

        proposals = []
        requests = []
        previous_envelopes = None
        previous_tip = TIP

        for sequence in (1, 2, 3):

            if sequence == 1:
                envelopes = make_envelopes(rig)

            else:
                next_snapshot = _snapshot()

                new_tip = (
                    "e" * 64
                    if sequence == 2
                    else "d" * 64
                )

                next_snapshot["chain"] = {
                    "tip_height": 136 + sequence,
                    "tip_hash": new_tip,
                    "anchor_height": 135 + sequence,
                    "anchor_hash": previous_tip,
                }

                next_snapshot["outpoint"]["confirmations"] = (
                    5 + sequence
                )

                next_snapshot["reserve"]["observed_tip_hash"] = (
                    new_tip
                )

                next_snapshot["accounting"]["observed_tip_hash"] = (
                    new_tip
                )

                envelopes = make_envelopes(
                    rig,
                    snapshot=next_snapshot,
                    sequence=sequence,
                    previous_by_source={
                        item.source_id: item.digest
                        for item in previous_envelopes
                    },
                )

                previous_tip = new_tip

            proposal = monitor.propose(
                rig["candidate"],
                envelopes,
                circuit_breaker=breaker,
                now=NOW,
            )

            request = make_request(proposal)

            assert all(
                item["sequence"] == sequence
                for item in request["target"].values()
            )

            if requests:
                assert request["expected"] == requests[-1]["target"]

            proposals.append(proposal)
            requests.append(request)
            previous_envelopes = envelopes

        assert len({
            proposal.proposal_hash
            for proposal in proposals
        }) == 3

        passed("THREE REAL SIGNED COORDINATOR PROPOSALS")

        original = tmp_path / "historical-cross-commit.sqlite3"
        paths.append(original)

        store = SQLiteWitness(str(original))

        try:
            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            receipts = [
                commit(store, request)
                for request in requests
            ]

            n = len(requests[0]["target"])

            assert n >= 2

            assert store.m1_read_checkpoints() == (
                requests[2]["target"]
            )

            healthy = snapshot(store)

            assert tuple(map(len, healthy)) == (
                n, 3, 3, 3 * n
            )

            passed("THREE COMPLETE ATOMIC COMMITS VERIFIED")

            for request, receipt in zip(requests, receipts):
                assert commit(store, request) == receipt
                assert snapshot(store) == healthy
                assert not store.db.in_transaction

            passed("ALL THREE HEALTHY RECEIPTS RECOVERABLE")

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch("time.time", return_value=expired):

                for request, receipt in zip(requests, receipts):
                    assert commit(store, request) == receipt
                    assert snapshot(store) == healthy

            passed("ALL HEALTHY RECEIPTS RECOVERABLE AFTER EXPIRATION")

            sid = next(iter(requests[0]["target"]))

            middle_hash = proposals[1].proposal_hash
            latest_hash = proposals[2].proposal_hash

            cases = (
                (
                    "middle-missing-archive",
                    "m1_evidence_commit_requests",
                    "DELETE FROM m1_evidence_commit_requests "
                    "WHERE proposal_hash=?",
                    (middle_hash,),
                ),
                (
                    "latest-missing-archive",
                    "m1_evidence_commit_requests",
                    "DELETE FROM m1_evidence_commit_requests "
                    "WHERE proposal_hash=?",
                    (latest_hash,),
                ),
                (
                    "middle-missing-history",
                    "m1_evidence_commit_history",
                    "DELETE FROM m1_evidence_commit_history "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, middle_hash),
                ),
                (
                    "latest-altered-history",
                    "m1_evidence_commit_history",
                    "UPDATE m1_evidence_commit_history "
                    "SET target_json='{}' "
                    "WHERE source_id=? AND proposal_hash=?",
                    (sid, latest_hash),
                ),
                (
                    "middle-noncanonical-archive",
                    "m1_evidence_commit_requests",
                    "UPDATE m1_evidence_commit_requests "
                    "SET request_json=request_json || ' ' "
                    "WHERE proposal_hash=?",
                    (middle_hash,),
                ),
                (
                    "latest-altered-receipt",
                    "m1_evidence_commit_receipts",
                    "UPDATE m1_evidence_commit_receipts "
                    "SET registry_revision=registry_revision+1 "
                    "WHERE proposal_hash=?",
                    (latest_hash,),
                ),
            )

            for label, table, sql, params in cases:

                damaged = tmp_path / (label + ".sqlite3")

                assert damaged.resolve().parent == (
                    tmp_path.resolve()
                )

                assert damaged.resolve() != original.resolve()
                assert not damaged.exists()

                paths.append(damaged)

                with closing(
                    sqlite3.connect(str(damaged))
                ) as copy_db:
                    store.db.backup(copy_db)
                    copy_db.commit()

                # Privileged fault injection restricted to
                # this disposable synthetic database copy.

                with closing(
                    sqlite3.connect(
                        str(damaged),
                        isolation_level=None,
                    )
                ) as fault_db:

                    triggers = fault_db.execute(
                        "SELECT name, sql FROM sqlite_master "
                        "WHERE type='trigger' AND tbl_name=?",
                        (table,),
                    ).fetchall()

                    assert triggers
                    assert all(row[1] for row in triggers)

                    fault_db.execute("BEGIN IMMEDIATE")

                    try:
                        for trigger_name, trigger_sql in triggers:

                            identifier = (
                                '"'
                                + trigger_name.replace('"', '""')
                                + '"'
                            )

                            fault_db.execute(
                                "DROP TRIGGER " + identifier
                            )

                        result = fault_db.execute(sql, params)
                        assert result.rowcount == 1

                        # Restore original trigger definitions
                        # before committing the test corruption.

                        for trigger_name, trigger_sql in triggers:
                            fault_db.execute(trigger_sql)

                        fault_db.execute("COMMIT")

                    except BaseException:
                        if fault_db.in_transaction:
                            fault_db.execute("ROLLBACK")
                        raise

                    assert fault_db.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()[0] == "ok"

                damaged_store = SQLiteWitness(str(damaged))

                try:
                    corrupted = snapshot(damaged_store)

                    assert corrupted != healthy

                    # Each request must be rejected, including
                    # the unaffected earlier receipt.

                    for request in requests:

                        with pytest.raises(ContractError):
                            commit(damaged_store, request)

                        assert snapshot(damaged_store) == corrupted
                        assert not damaged_store.db.in_transaction

                    passed(
                        label.upper()
                        + " BLOCKS ALL THREE RECEIPTS"
                    )

                    with patch("time.time", return_value=expired):

                        for request in requests:

                            with pytest.raises(ContractError):
                                commit(damaged_store, request)

                            assert (
                                snapshot(damaged_store)
                                == corrupted
                            )

                            assert not damaged_store.db.in_transaction

                    passed(
                        label.upper()
                        + " CANNOT BYPASS AFTER EXPIRATION"
                    )

                    assert (
                        damaged_store.m1_read_registry_state()
                        == registry_target
                    )

                    assert (
                        damaged_store.m1_read_circuit_breaker()
                        == breaker_target
                    )

                    assert damaged_store.db.execute(
                        "SELECT COUNT(*) FROM witness_state"
                    ).fetchone()[0] == 0

                finally:
                    close(damaged_store)

                assert snapshot(store) == healthy

            passed("HEALTHY ORIGINAL DATABASE PRESERVED")

            close(store)
            store = SQLiteWitness(str(original))

            assert snapshot(store) == healthy

            for request, receipt in zip(requests, receipts):
                assert commit(store, request) == receipt
                assert snapshot(store) == healthy
                assert not store.db.in_transaction

            passed("HEALTHY REOPEN RECOVERS ALL THREE RECEIPTS")

            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target

            passed("GOVERNANCE CONTROLS PRESERVED")

            for proposal in proposals:

                assert proposal.payload["proposal_state"] == (
                    "proposed_only"
                )

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):
                    assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("SQLITE INTEGRITY AND TRANSACTION STATE VERIFIED")

        finally:
            close(store)

    assert len(paths) == 7

    for path in paths:
        assert path.resolve().parent == tmp_path.resolve()
        path.unlink()
        assert not path.exists()

    passed("ALL SEVEN TEMPORARY DATABASES REMOVED")

    # Four initial groups, twelve corruption groups,
    # and six final verification groups.

    assert len(checks) == 22

    print("PATCH 10E.9G HISTORICAL CROSS COMMIT: 22/22 PASS")


def test_m1_s2_independent_root_public_key_binding(rig, tmp_path):
    import base64
    import hashlib
    from dataclasses import asdict
    from unittest.mock import patch

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
    )

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry
    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_b64 = base64.b64encode(root_public).decode("ascii")
    root_pin = hashlib.sha256(root_public).hexdigest()

    root_config = {
        "root_public_key_b64": root_b64,
        "pinned_root_fingerprint": root_pin,
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    wrong_public = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    assert wrong_public != root_public

    wrong_b64 = base64.b64encode(wrong_public).decode("ascii")
    wrong_pin = hashlib.sha256(wrong_public).hexdigest()

    alphabet = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz"
        "0123456789+/"
    )

    assert len(root_b64) == 44
    assert root_b64.endswith("=")

    last_index = alphabet.index(root_b64[-2])

    assert last_index % 4 == 0

    noncanonical = (
        root_b64[:-2]
        + alphabet[last_index + 1]
        + "="
    )

    assert noncanonical != root_b64

    assert base64.b64decode(
        noncanonical,
        validate=True,
    ) == root_public

    cases = (
        (
            "WRONG ED25519 KEY",
            {"root_public_key_b64": wrong_b64},
            "independent root public key fingerprint mismatch",
        ),
        (
            "EMPTY KEY",
            {"root_public_key_b64": ""},
            "invalid independent root public key encoding",
        ),
        (
            "NULL KEY",
            {"root_public_key_b64": None},
            "invalid independent root public key encoding",
        ),
        (
            "INTEGER KEY",
            {"root_public_key_b64": 123},
            "invalid independent root public key encoding",
        ),
        (
            "BYTES INSTEAD OF TEXT",
            {"root_public_key_b64": root_b64.encode("ascii")},
            "invalid independent root public key encoding",
        ),
        (
            "MALFORMED BASE64",
            {"root_public_key_b64": "!" * 44},
            "invalid independent root public key encoding",
        ),
        (
            "NON ASCII BASE64",
            {"root_public_key_b64": chr(233) * 44},
            "invalid independent root public key encoding",
        ),
        (
            "MISSING BASE64 PADDING",
            {"root_public_key_b64": root_b64[:-1]},
            "invalid independent root public key encoding",
        ),
        (
            "NONCANONICAL BASE64",
            {"root_public_key_b64": noncanonical},
            "noncanonical independent root public key encoding",
        ),
        (
            "31 BYTE KEY",
            {
                "root_public_key_b64":
                    base64.b64encode(bytes(31)).decode("ascii")
            },
            "invalid independent root public key length",
        ),
        (
            "33 BYTE KEY",
            {
                "root_public_key_b64":
                    base64.b64encode(bytes(33)).decode("ascii")
            },
            "invalid independent root public key length",
        ),
        (
            "WRONG ROOT PIN",
            {"pinned_root_fingerprint": wrong_pin},
            "independent root pin mismatch",
        ),
        (
            "WRONG KEY AND MATCHING WRONG PIN",
            {
                "root_public_key_b64": wrong_b64,
                "pinned_root_fingerprint": wrong_pin,
            },
            "independent root pin mismatch",
        ),
        (
            "NULL ROOT PIN",
            {"pinned_root_fingerprint": None},
            "independent root pin mismatch",
        ),
    )

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def snapshot(store):
        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    def commit(store, request, **overrides):
        return store.m1_commit_control_bound_evidence_batch(
            **{**request, **overrides}
        )

    def reject_before_transaction(
        store,
        request,
        overrides,
        message,
    ):
        before = snapshot(store)
        statements = []

        store.db.set_trace_callback(statements.append)

        try:
            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                wraps=store._m1_verify_global_evidence_history_locked,
            ) as gate, patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                wraps=store._m1_verify_evidence_commit_controls_locked,
            ) as controls:

                with pytest.raises(ContractError) as err:
                    commit(store, request, **overrides)

                assert message in str(err.value)
                assert gate.call_count == 0
                assert controls.call_count == 0

        finally:
            store.db.set_trace_callback(None)

        assert statements == []
        assert not store.db.in_transaction
        assert snapshot(store) == before

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        assert root_pin == registry.root_fingerprint

        passed("REAL SIGNED PROPOSAL AND ROOT PIN VERIFIED")

        path = tmp_path / "independent-root-binding.sqlite3"
        store = SQLiteWitness(str(path))

        try:
            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            empty = snapshot(store)

            assert tuple(map(len, empty[0])) == (
                0, 0, 0, 0
            )

            passed("SIGNED CONTROLS AND EMPTY HISTORY VERIFIED")

            for label, overrides, message in cases:

                reject_before_transaction(
                    store,
                    request,
                    overrides,
                    message,
                )

                passed("FRESH " + label + " REJECTED")

            assert snapshot(store) == empty

            # Missing required public key argument.

            missing_key = dict(request)
            del missing_key["root_public_key_b64"]

            with pytest.raises(TypeError):
                store.m1_commit_control_bound_evidence_batch(
                    **missing_key
                )

            assert snapshot(store) == empty
            assert not store.db.in_transaction

            passed("FRESH MISSING ROOT KEY REJECTED")

            # Valid key with expired governance must not
            # produce a new commit.

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch("time.time", return_value=expired):

                with pytest.raises(ContractError):
                    commit(store, request)

                assert snapshot(store) == empty
                assert not store.db.in_transaction

            passed("VALID ROOT CANNOT AUTHORIZE EXPIRED FRESH COMMIT")

            receipt = commit(store, request)

            assert receipt["root_fingerprint"] == root_pin
            assert store.m1_read_checkpoints() == target

            healthy = snapshot(store)
            n = len(target)

            assert tuple(map(len, healthy[0])) == (
                n, 1, 1, n
            )

            passed("VALID ROOT FRESH ATOMIC COMMIT")

            assert commit(store, request) == receipt
            assert snapshot(store) == healthy
            assert not store.db.in_transaction

            passed("VALID ROOT HISTORICAL RECOVERY")

            for label, overrides, message in cases:

                reject_before_transaction(
                    store,
                    request,
                    overrides,
                    message,
                )

                passed("HISTORICAL " + label + " REJECTED")

            with pytest.raises(TypeError):
                store.m1_commit_control_bound_evidence_batch(
                    **missing_key
                )

            assert snapshot(store) == healthy
            assert not store.db.in_transaction

            passed("HISTORICAL MISSING ROOT KEY REJECTED")

            with patch("time.time", return_value=expired):

                assert commit(store, request) == receipt
                assert snapshot(store) == healthy
                assert not store.db.in_transaction

                passed("VALID HISTORICAL ROOT RECOVERY AFTER EXPIRATION")

                for label, overrides, message in cases:

                    reject_before_transaction(
                        store,
                        request,
                        overrides,
                        message,
                    )

                passed("ALL INVALID ROOT VECTORS REJECTED AFTER EXPIRATION")

            close(store)
            store = SQLiteWitness(str(path))

            assert snapshot(store) == healthy
            assert commit(store, request) == receipt
            assert not store.db.in_transaction

            passed("VALID ROOT RECOVERY AFTER DURABLE REOPEN")

            reject_before_transaction(
                store,
                request,
                {"root_public_key_b64": wrong_b64},
                "independent root public key fingerprint mismatch",
            )

            passed("WRONG ROOT REJECTED AFTER DURABLE REOPEN")

            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target
            assert snapshot(store) == healthy

            passed("GOVERNANCE AND DURABLE HISTORY PRESERVED")

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):
                assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("SQLITE INTEGRITY VERIFIED")

        finally:
            close(store)

    assert path.resolve().parent == tmp_path.resolve()

    path.unlink()
    assert not path.exists()

    passed("TEMPORARY DATABASE REMOVED")

    expected_groups = 2 * len(cases) + 15

    assert len(checks) == expected_groups

    print(
        "PATCH 10E.10B ROOT KEY ACCEPTANCE: "
        + str(len(checks))
        + "/"
        + str(expected_groups)
        + " PASS"
    )


def test_m1_s2_governance_rotation_historical_recovery(rig, tmp_path):
    from dataclasses import asdict, replace
    from copy import deepcopy
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry1 = monitor.trust_registry
    manifest1 = registry1.export_signed_manifest()

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    governance_private = [
        *rig["governance_private"],
        Ed25519PrivateKey.generate(),
    ]

    assert len(governance_private) == 3

    governance_records = make_governance_records(
        governance_private
    )

    rotated_records = [
        governance_records[0],
        replace(
            governance_records[1],
            status="revoked",
        ),
        governance_records[2],
    ]

    manifest2, registry2 = make_registry_manifest(
        rig["records"],
        rig["root_key"],
        governance_keys=rotated_records,
        revision=2,
        previous=registry1.manifest_digest,
    )

    def registry_target(registry):
        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    target1 = registry_target(registry1)
    target2 = registry_target(registry2)

    breaker1 = make_breaker(rig)

    def signed_breaker(
        version,
        previous,
        *,
        state,
        signers,
    ):
        unsigned = CircuitBreakerState(
            state=state,
            version=version,
            changed_at=NOW,
            expires_at=NOW + 90,
            previous_digest=previous,
            reason="M1-S2 historical rotation acceptance",
            signatures=(),
        )

        signatures = tuple({
            "key_id": governance_records[i].key_id,
            "signature_b64": base64.b64encode(
                governance_private[i].sign(
                    unsigned.signing_bytes()
                )
            ).decode("ascii"),
        } for i in signers)

        return replace(
            unsigned,
            signatures=signatures,
        )

    breaker2 = signed_breaker(
        2,
        breaker1.digest,
        state="open",
        signers=(0,),
    )

    breaker3 = signed_breaker(
        3,
        breaker2.digest,
        state="closed",
        signers=(0, 2),
    )

    revoked_breaker = signed_breaker(
        3,
        breaker2.digest,
        state="closed",
        signers=(0, 1),
    )

    def breaker_target(breaker):
        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    btarget1 = breaker_target(breaker1)
    btarget2 = breaker_target(breaker2)
    btarget3 = breaker_target(breaker3)

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def evidence_snapshot(store):
        return tuple(
            tuple(
                tuple(row)
                for row in store.db.execute(
                    "SELECT * FROM " + table
                    + " ORDER BY rowid"
                ).fetchall()
            )
            for table in tables
        )

    def snapshot(store):
        return (
            evidence_snapshot(store),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def make_request(proposal, manifest, breaker, builder):
        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = builder._witness_checkpoint_from_expected(
                record
            )

            new = builder._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        return {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

    def commit(store, request):
        return store.m1_commit_control_bound_evidence_batch(
            **request
        )

    def reject(store, request, message=None):
        before = snapshot(store)

        with pytest.raises(ContractError) as err:
            commit(store, request)

        if message is not None:
            assert message in str(err.value)

        assert snapshot(store) == before
        assert not store.db.in_transaction

    def recover(store, request, receipt):
        before = snapshot(store)
        statements = []

        store.db.set_trace_callback(statements.append)

        try:
            with patch.object(
                store,
                "_m1_verify_global_evidence_history_locked",
                wraps=(
                    store._m1_verify_global_evidence_history_locked
                ),
            ) as gate, patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                wraps=(
                    store._m1_verify_evidence_commit_controls_locked
                ),
            ) as controls, patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                wraps=(
                    store._m1_compare_and_advance_batch_locked
                ),
            ) as cas:

                assert commit(store, request) == receipt

                assert gate.call_count == 1
                assert controls.call_count == 0
                assert cas.call_count == 0

        finally:
            store.db.set_trace_callback(None)

        assert statements

        for statement in statements:
            command = statement.lstrip().split()[0].upper()

            assert command in {
                "BEGIN",
                "SELECT",
                "COMMIT",
            }

        assert snapshot(store) == before
        assert not store.db.in_transaction

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    with patch("time.time", return_value=NOW):

        first_envelopes = make_envelopes(rig)

        first = monitor.propose(
            rig["candidate"],
            first_envelopes,
            circuit_breaker=breaker1,
            now=NOW,
        )

        request1 = make_request(
            first,
            manifest1,
            breaker1,
            monitor,
        )

        passed("ORIGINAL SIGNED COORDINATOR PROPOSAL")

        next_snapshot = _snapshot()

        next_snapshot["chain"] = {
            "tip_height": 138,
            "tip_hash": "e" * 64,
            "anchor_height": 137,
            "anchor_hash": TIP,
        }

        next_snapshot["outpoint"]["confirmations"] = 7

        next_snapshot["reserve"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_snapshot["accounting"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_envelopes = make_envelopes(
            rig,
            snapshot=next_snapshot,
            sequence=2,
            previous_by_source={
                item.source_id: item.digest
                for item in first_envelopes
            },
        )

        stale = monitor.propose(
            rig["candidate"],
            next_envelopes,
            circuit_breaker=breaker1,
            now=NOW,
        )

        stale_request = make_request(
            stale,
            manifest1,
            breaker1,
            monitor,
        )

        assert stale_request["expected"] == request1["target"]
        assert stale.proposal_hash != first.proposal_hash

        passed("UNCOMMITTED STALE GOVERNANCE REQUEST PREPARED")

        path = tmp_path / "governance-receipt-recovery.sqlite3"
        store = SQLiteWitness(str(path))

        try:
            assert store.m1_compare_and_set_signed_registry(
                None,
                target1,
                signed_manifest=manifest1,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                btarget1,
                signed_manifest=manifest1,
                **root_config,
            ) is True

            passed("ORIGINAL SIGNED GOVERNANCE INITIALIZED")

            receipt1 = commit(store, request1)

            n = len(request1["target"])

            baseline = evidence_snapshot(store)

            assert tuple(map(len, baseline)) == (
                n, 1, 1, n
            )

            assert receipt1["registry_revision"] == 1
            assert receipt1["breaker_version"] == 1

            passed("ORIGINAL FOUR COMPONENT COMMIT VERIFIED")

            recover(store, request1, receipt1)

            passed("ORIGINAL HISTORICAL RECOVERY VERIFIED")

            assert store.m1_compare_and_set_signed_registry(
                target1,
                target2,
                signed_manifest=manifest2,
                **root_config,
            ) is True

            assert store.m1_read_registry_state() == target2
            assert store.m1_read_circuit_breaker() == btarget1
            assert evidence_snapshot(store) == baseline

            passed("REGISTRY ROTATION PRESERVES EVIDENCE HISTORY")

            recover(store, request1, receipt1)

            passed("ORIGINAL RECEIPT RECOVERED AFTER KEY REVOCATION")

            reject(
                store,
                stale_request,
                "independent registry verification failed",
            )

            passed("UNCOMMITTED OLD REGISTRY REQUEST REJECTED")

            before = snapshot(store)

            with pytest.raises(ContractError):

                store.m1_compare_and_set_signed_circuit_breaker(
                    btarget1,
                    btarget1,
                    signed_manifest=manifest2,
                    **root_config,
                )

            assert snapshot(store) == before
            assert not store.db.in_transaction

            passed("OLD BREAKER REPLAY UNDER REVOKED KEY REJECTED")

            assert store.m1_compare_and_set_signed_circuit_breaker(
                btarget1,
                btarget2,
                signed_manifest=manifest2,
                **root_config,
            ) is True

            assert store.m1_read_circuit_breaker() == btarget2
            assert evidence_snapshot(store) == baseline

            passed("ROTATED GOVERNANCE OPENS BREAKER")

            recover(store, request1, receipt1)

            passed("HISTORICAL RECOVERY ALLOWED WHILE BREAKER OPEN")

            reject(store, stale_request)

            passed("STALE FRESH REQUEST REJECTED WHILE BREAKER OPEN")

            before = snapshot(store)

            with pytest.raises(ContractError):
                store.m1_compare_and_set_signed_circuit_breaker(
                    btarget2,
                    breaker_target(revoked_breaker),
                    signed_manifest=manifest2,
                    **root_config,
                )

            assert snapshot(store) == before
            assert not store.db.in_transaction

            passed("REVOKED SIGNER CANNOT CLOSE BREAKER")

            assert store.m1_compare_and_set_signed_circuit_breaker(
                btarget2,
                btarget3,
                signed_manifest=manifest2,
                **root_config,
            ) is True

            assert store.m1_read_circuit_breaker() == btarget3
            assert evidence_snapshot(store) == baseline

            passed("ROTATED ACTIVE QUORUM CLOSES BREAKER")

            recover(store, request1, receipt1)

            passed("ORIGINAL RECEIPT RECOVERED UNDER NEW CLOSED QUORUM")

            reject(store, stale_request)

            passed("STALE REQUEST REMAINS REJECTED AFTER VALID CLOSE")

            # A separate synthetic Coordinator database produces
            # the valid sequence-two proposal under rotated controls.
            #
            # Do not attempt to overwrite the immutable stale
            # proposal in the original Coordinator database.

            from services.settlement_intent_m1 import (
                SettlementIntentMonitor,
                _canonical,
                _sha256,
                PROPOSAL_DOMAIN,
            )

            # Rebind the existing real synthetic proposal to
            # the independently signed rotated controls.
            # Evidence and predecessor identities remain exact.
            # This tests the Witness contract directly, not
            # Coordinator generation under rotated governance.

            def rebind(manifest, registry, breaker):
                request = deepcopy(stale_request)
                payload = request["proposal_payload"]

                payload.update({
                    "trust_registry_revision":
                        registry.revision,
                    "trust_registry_digest":
                        registry.manifest_digest,
                    "trust_root_fingerprint":
                        registry.root_fingerprint,
                    "circuit_breaker_version":
                        breaker.version,
                    "circuit_breaker_digest":
                        breaker.digest,
                })

                proposal_hash = _sha256(
                    PROPOSAL_DOMAIN + _canonical(payload)
                )

                request["proposal_hash"] = proposal_hash

                for checkpoint in request["target"].values():
                    checkpoint["proposal_hash"] = proposal_hash

                request["signed_manifest"] = manifest
                request["signed_breaker"] = breaker.as_record()

                return request

            revoked_request = rebind(
                manifest2,
                registry2,
                breaker1,
            )

            reject(
                store,
                revoked_request,
                "independent breaker verification failed",
            )

            passed("CURRENT REGISTRY CANNOT_REAUTHORIZE_REVOKED_BREAKER")

            open_request = rebind(
                manifest2,
                registry2,
                breaker2,
            )

            reject(store, open_request)

            passed("SIGNED OPEN BREAKER CANNOT_AUTHORIZE_EVIDENCE_COMMIT")

            rotated_request = rebind(
                manifest2,
                registry2,
                breaker3,
            )

            assert rotated_request["expected"] == (
                request1["target"]
            )

            assert rotated_request["proposal_hash"] not in {
                first.proposal_hash,
                stale.proposal_hash,
            }

            passed("ROTATED CONTROL BOUND WITNESS REQUEST PREPARED")

            receipt2 = commit(store, rotated_request)

            assert receipt2["registry_revision"] == 2
            assert receipt2["breaker_version"] == 3

            assert receipt2["registry_digest"] == (
                registry2.manifest_digest
            )

            assert receipt2["breaker_digest"] == (
                breaker3.digest
            )

            healthy = snapshot(store)

            assert tuple(map(len, healthy[0])) == (
                n, 2, 2, 2 * n
            )

            assert store.m1_read_checkpoints() == (
                rotated_request["target"]
            )

            passed("NEW ROTATED GOVERNANCE COMMIT VERIFIED")

            recover(store, request1, receipt1)
            recover(store, rotated_request, receipt2)

            passed("BOTH HISTORICAL GOVERNANCE REVISIONS RECOVERABLE")

            reject(store, stale_request)

            passed("STALE UNCOMMITTED REQUEST NEVER_RECEIVES_RECEIPT")

            wrong_key_request = dict(request1)

            wrong_key_request["root_public_key_b64"] = (
                base64.b64encode(bytes(32)).decode("ascii")
            )

            reject(
                store,
                wrong_key_request,
                "independent root public key fingerprint mismatch",
            )

            passed("WRONG ROOT CANNOT RECOVER ORIGINAL RECEIPT")

            expired = max(
                registry1.expires_at,
                registry2.expires_at,
                breaker1.expires_at,
                breaker3.expires_at,
            ) + 1

            with patch("time.time", return_value=expired):

                recover(store, request1, receipt1)
                recover(store, rotated_request, receipt2)

                reject(store, stale_request)
                reject(store, wrong_key_request)

            passed("ROTATED RECEIPT RECOVERY SAFE AFTER EXPIRATION")

            close(store)
            store = SQLiteWitness(str(path))

            assert snapshot(store) == healthy

            recover(store, request1, receipt1)
            recover(store, rotated_request, receipt2)

            reject(store, stale_request)

            passed("BOTH RECEIPTS RECOVERABLE AFTER DURABLE REOPEN")

            assert store.m1_read_registry_state() == target2
            assert store.m1_read_circuit_breaker() == btarget3
            assert snapshot(store) == healthy

            passed("ROTATED GOVERNANCE HIGH WATER PRESERVED")

            for request in (
                request1,
                stale_request,
                rotated_request,
            ):
                payload = request["proposal_payload"]

                assert payload["proposal_state"] == "proposed_only"

                for field in (
                    "authorization_grant",
                    "reservation",
                    "execution",
                ):
                    assert payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("SQLITE INTEGRITY VERIFIED")

        finally:
            close(store)

    assert path.resolve().parent == tmp_path.resolve()

    path.unlink()
    assert not path.exists()

    passed("TEMPORARY DATABASE REMOVED")

    assert len(checks) == 29

    print("PATCH 10E.11B GOVERNANCE RECOVERY: 29/29 PASS")


def test_m1_s2_evidence_commit_clock_hardening(rig, tmp_path):
    from dataclasses import asdict
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry = monitor.trust_registry
    manifest = registry.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def snapshot(store):
        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def counts(store):
        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def commit(store, request):
        return store.m1_commit_control_bound_evidence_batch(
            **request
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        passed("REAL SIGNED COORDINATOR PROPOSAL")

        path = tmp_path / "clock-hardening.sqlite3"
        store = SQLiteWitness(str(path))

        try:
            assert store.m1_compare_and_set_signed_registry(
                None,
                registry_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            assert store.m1_compare_and_set_signed_circuit_breaker(
                None,
                breaker_target,
                signed_manifest=manifest,
                **root_config,
            ) is True

            baseline = snapshot(store)

            assert counts(store) == (0, 0, 0, 0)

            passed("SIGNED CONTROLS AND EMPTY HISTORY VERIFIED")

            original_controls = (
                store._m1_verify_evidence_commit_controls_locked
            )

            original_cas = (
                store._m1_compare_and_advance_batch_locked
            )

            original_global = (
                store._m1_verify_global_evidence_history_locked
            )

            n = len(target)

            def reject_at_stage(
                stage,
                initial_time,
                changed_time,
                message,
            ):
                before = snapshot(store)

                clock = [initial_time]
                events = []

                def read_clock():
                    return clock[0]

                def observed_controls(**kwargs):
                    assert store.db.in_transaction

                    result = original_controls(**kwargs)

                    events.append(
                        ("controls", counts(store))
                    )

                    if stage == "controls":
                        clock[0] = changed_time

                    return result

                def observed_cas(*args, **kwargs):
                    assert store.db.in_transaction

                    result = original_cas(*args, **kwargs)

                    assert result is True

                    events.append(
                        ("cas", counts(store))
                    )

                    if stage == "cas":
                        clock[0] = changed_time

                    return result

                def observed_global():
                    assert store.db.in_transaction

                    result = original_global()

                    state = counts(store)

                    events.append(("global", state))

                    if stage == "final" and state[1] == 1:
                        clock[0] = changed_time

                    return result

                with patch(
                    "time.time",
                    side_effect=read_clock,
                ), patch.object(
                    store,
                    "_m1_verify_evidence_commit_controls_locked",
                    side_effect=observed_controls,
                ), patch.object(
                    store,
                    "_m1_compare_and_advance_batch_locked",
                    side_effect=observed_cas,
                ), patch.object(
                    store,
                    "_m1_verify_global_evidence_history_locked",
                    side_effect=observed_global,
                ):

                    with pytest.raises(ContractError) as err:
                        commit(store, request)

                    assert message in str(err.value)

                assert snapshot(store) == before
                assert not store.db.in_transaction

                assert events[0] == (
                    "global", (0, 0, 0, 0)
                )

                if stage == "controls":

                    assert events == [
                        ("global", (0, 0, 0, 0)),
                        ("controls", (0, 0, 0, 0)),
                    ]

                elif stage == "cas":

                    assert events == [
                        ("global", (0, 0, 0, 0)),
                        ("controls", (0, 0, 0, 0)),
                        ("cas", (n, 0, 0, 0)),
                    ]

                elif stage == "final":

                    assert events == [
                        ("global", (0, 0, 0, 0)),
                        ("controls", (0, 0, 0, 0)),
                        ("cas", (n, 0, 0, 0)),
                        ("global", (n, 1, 1, n)),
                    ]

                else:
                    raise AssertionError("unknown fault stage")

            valid_start = max(
                NOW,
                registry.not_before,
                breaker.changed_at,
            )

            deadline = min(
                registry.expires_at,
                breaker.expires_at,
            )

            assert valid_start + 2 < deadline

            # Rollback while both timestamps are still
            # inside the valid governance window.

            for stage in (
                "controls",
                "cas",
                "final",
            ):

                reject_at_stage(
                    stage,
                    valid_start + 2,
                    valid_start + 1,
                    "witness clock moved backwards",
                )

                passed(
                    stage.upper()
                    + " IN WINDOW CLOCK ROLLBACK REJECTED"
                )

            # Exact expiration boundary must fail closed.

            expiration_message = (
                "registry expired before commit"
                if registry.expires_at <= breaker.expires_at
                else "breaker expired before commit"
            )

            for stage in (
                "controls",
                "cas",
                "final",
            ):

                reject_at_stage(
                    stage,
                    valid_start,
                    deadline,
                    expiration_message,
                )

                passed(
                    stage.upper()
                    + " EXACT EXPIRATION BOUNDARY REJECTED"
                )

            # Time beyond the validity window.

            for stage in (
                "controls",
                "cas",
                "final",
            ):

                reject_at_stage(
                    stage,
                    valid_start,
                    deadline + 1,
                    expiration_message,
                )

                passed(
                    stage.upper()
                    + " EXPIRED TIME REJECTED"
                )

            # Rollback beyond the breaker lower bound.

            for stage in (
                "controls",
                "cas",
                "final",
            ):

                reject_at_stage(
                    stage,
                    valid_start,
                    breaker.changed_at - 1,
                    "witness clock moved backwards",
                )

                passed(
                    stage.upper()
                    + " BELOW BREAKER START REJECTED"
                )

            # The independent controls verifier must
            # reject a breaker which is not yet valid.

            with patch(
                "time.time",
                return_value=breaker.changed_at - 1,
            ):

                with pytest.raises(ContractError):
                    commit(store, request)

            assert snapshot(store) == baseline
            assert not store.db.in_transaction

            passed("FUTURE BREAKER CANNOT AUTHORIZE FRESH COMMIT")

            # Exercise the wrapper lower-bound check
            # independently from the controls verifier.
            #
            # Deliberately substitute only the verifier result.
            # Do not bypass CAS or transaction validation.

            with patch(
                "time.time",
                return_value=breaker.changed_at - 1,
            ), patch.object(
                store,
                "_m1_verify_evidence_commit_controls_locked",
                return_value=(registry, breaker),
            ), patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                wraps=original_cas,
            ) as cas:

                expected_message = (
                    "registry not yet valid"
                    if breaker.changed_at - 1 < registry.not_before
                    else "breaker not yet valid"
                )

                with pytest.raises(
                    ContractError,
                    match=expected_message,
                ):
                    commit(store, request)

                assert cas.call_count == 0

            assert snapshot(store) == baseline
            assert not store.db.in_transaction

            passed("WRAPPER LOWER BOUND DEFENSE VERIFIED")

            # Ensure no failed attempt created any
            # durable evidence or governance changes.

            assert snapshot(store) == baseline
            assert counts(store) == (0, 0, 0, 0)

            passed("ALL CLOCK FAILURES PRESERVE DURABLE BASELINE")

            # Positive acceptance at the lower end
            # of the combined validity window.

            lower_bound = max(
                registry.not_before,
                breaker.changed_at,
            )

            assert lower_bound < deadline

            with patch(
                "time.time",
                return_value=lower_bound,
            ):

                receipt = commit(store, request)

            assert receipt["committed_at"] == lower_bound

            assert counts(store) == (
                n, 1, 1, n
            )

            assert store.m1_read_checkpoints() == target

            healthy = snapshot(store)

            passed("EXACT VALID LOWER BOUND COMMIT ACCEPTED")

            assert commit(store, request) == receipt
            assert snapshot(store) == healthy
            assert not store.db.in_transaction

            passed("EXACT HISTORICAL RECEIPT RECOVERED")

            # Historical recovery is not new authorization.
            # Current clock validity is intentionally irrelevant
            # to an exact previously committed receipt.

            expired = max(
                registry.expires_at,
                breaker.expires_at,
            ) + 1

            with patch("time.time", return_value=expired):

                assert commit(store, request) == receipt
                assert snapshot(store) == healthy
                assert not store.db.in_transaction

            passed("HISTORICAL RECOVERY AFTER EXPIRATION PRESERVED")

            with patch(
                "time.time",
                return_value=lower_bound - 1,
            ):

                assert commit(store, request) == receipt
                assert snapshot(store) == healthy
                assert not store.db.in_transaction

            passed("HISTORICAL RECOVERY BEFORE ORIGINAL WINDOW PRESERVED")

            close(store)
            store = SQLiteWitness(str(path))

            assert snapshot(store) == healthy
            assert commit(store, request) == receipt

            passed("DURABLE REOPEN AND RECEIPT RECOVERY VERIFIED")

            assert store.m1_read_registry_state() == registry_target
            assert store.m1_read_circuit_breaker() == breaker_target
            assert snapshot(store) == healthy

            passed("GOVERNANCE AND HISTORY PRESERVED")

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):
                assert proposal.payload[field] is None

            assert store.db.execute(
                "SELECT COUNT(*) FROM witness_state"
            ).fetchone()[0] == 0

            passed("PROPOSAL ONLY INVARIANTS PRESERVED")

            assert store.db.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            assert not store.db.in_transaction

            passed("SQLITE INTEGRITY AND TRANSACTION STATE VERIFIED")

        finally:
            close(store)

    assert path.resolve().parent == tmp_path.resolve()

    path.unlink()

    assert not path.exists()

    passed("TEMPORARY DATABASE REMOVED")

    assert len(checks) == 26

    print("PATCH 10E.12B CLOCK HARDENING: 26/26 PASS")


def test_m1_s2_concurrent_registry_evidence_commit(rig, tmp_path):
    import threading
    import sqlite3
    from contextlib import ExitStack
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import asdict, replace
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry1 = monitor.trust_registry
    manifest1 = registry1.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    governance_private = [
        *rig["governance_private"],
        Ed25519PrivateKey.generate(),
    ]

    records = make_governance_records(governance_private)

    rotated = [
        records[0],
        replace(records[1], status="revoked"),
        records[2],
    ]

    manifest2, registry2 = make_registry_manifest(
        rig["records"],
        rig["root_key"],
        governance_keys=rotated,
        revision=2,
        previous=registry1.manifest_digest,
    )

    def registry_target(registry):
        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    target1 = registry_target(registry1)
    target2 = registry_target(registry2)

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def counts(store):
        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def snapshot(store):
        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest1,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        n = len(target)

        assert n >= 2
        assert registry2.revision == registry1.revision + 1
        assert registry2.previous_digest == registry1.manifest_digest

        passed("REAL SIGNED PROPOSAL AND ROTATION PREPARED")

        def run_scenario(evidence_first):

            label = (
                "EVIDENCE FIRST"
                if evidence_first
                else "ROTATION FIRST"
            )

            filename = (
                "evidence-first.sqlite3"
                if evidence_first
                else "rotation-first.sqlite3"
            )

            path = tmp_path / filename

            assert not path.exists()
            assert path.resolve().parent == tmp_path.resolve()

            with ExitStack() as cleanup:

                evidence = SQLiteWitness(str(path))
                cleanup.callback(close, evidence)

                assert evidence.m1_compare_and_set_signed_registry(
                    None,
                    target1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert evidence.m1_compare_and_set_signed_circuit_breaker(
                    None,
                    breaker_target,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                rotation = SQLiteWitness(str(path))
                cleanup.callback(close, rotation)

                observer = SQLiteWitness(str(path))
                cleanup.callback(close, observer)

                assert evidence.db is not rotation.db
                assert evidence.lock is not rotation.lock

                for store in (evidence, rotation, observer):

                    assert store.db.execute(
                        "PRAGMA journal_mode"
                    ).fetchone()[0].lower() == "wal"

                    assert store.db.execute(
                        "PRAGMA synchronous"
                    ).fetchone()[0] == 2

                    assert store.db.execute(
                        "PRAGMA busy_timeout"
                    ).fetchone()[0] == 15000

                    assert counts(store) == (0, 0, 0, 0)
                    assert store.m1_read_registry_state() == target1
                    assert not store.db.in_transaction

                passed(label + " INDEPENDENT CONNECTIONS VERIFIED")

                baseline = snapshot(observer)

                owner_ready = threading.Event()
                contender_attempted = threading.Event()
                release_owner = threading.Event()

                evidence_done = threading.Event()
                rotation_done = threading.Event()

                owner = evidence if evidence_first else rotation
                contender = rotation if evidence_first else evidence

                owner_trace = []
                contender_trace = []
                owner_stage = []

                owner_thread_ids = []
                contender_thread_ids = []

                original_controls = (
                    evidence._m1_verify_evidence_commit_controls_locked
                )

                original_registry_cas = (
                    rotation._m1_registry_cas_locked
                )

                def pause_owner():

                    assert owner.db.in_transaction

                    owner_thread_ids.append(
                        threading.get_ident()
                    )

                    owner_ready.set()

                    if not release_owner.wait(timeout=10):
                        raise AssertionError(
                            "OWNER RELEASE TIMEOUT"
                        )

                def held_controls(**kwargs):

                    result = original_controls(**kwargs)

                    assert counts(evidence) == (0, 0, 0, 0)

                    owner_stage.append(
                        "verified-evidence-controls"
                    )

                    pause_owner()

                    return result

                def held_registry(*args, **kwargs):

                    result = original_registry_cas(
                        *args,
                        **kwargs,
                    )

                    assert result is True

                    assert rotation.m1_read_registry_state() == (
                        target2
                    )

                    owner_stage.append(
                        "staged-registry-rotation"
                    )

                    pause_owner()

                    return result

                def trace_owner(statement):

                    owner_trace.append(statement)

                def trace_contender(statement):

                    contender_trace.append(statement)

                    if statement.strip().upper() == "BEGIN IMMEDIATE":

                        contender_thread_ids.append(
                            threading.get_ident()
                        )

                        contender_attempted.set()

                def commit_evidence():

                    try:
                        return evidence.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                    finally:
                        evidence_done.set()

                def rotate_registry():

                    try:
                        return rotation.m1_compare_and_set_signed_registry(
                            target1,
                            target2,
                            signed_manifest=manifest2,
                            **root_config,
                        )

                    finally:
                        rotation_done.set()

                owner.db.set_trace_callback(trace_owner)
                contender.db.set_trace_callback(trace_contender)

                owner_done = (
                    evidence_done
                    if evidence_first
                    else rotation_done
                )

                contender_done = (
                    rotation_done
                    if evidence_first
                    else evidence_done
                )

                try:

                    if evidence_first:
                        gate_patch = patch.object(
                            evidence,
                            "_m1_verify_evidence_commit_controls_locked",
                            side_effect=held_controls,
                        )
                    else:
                        gate_patch = patch.object(
                            rotation,
                            "_m1_registry_cas_locked",
                            side_effect=held_registry,
                        )

                    with gate_patch:

                        with ThreadPoolExecutor(
                            max_workers=2
                        ) as pool:

                            try:

                                if evidence_first:

                                    first_future = pool.submit(
                                        commit_evidence
                                    )

                                else:

                                    first_future = pool.submit(
                                        rotate_registry
                                    )

                                assert owner_ready.wait(timeout=5)
                                assert not owner_done.is_set()

                                expected_stage = (
                                    "verified-evidence-controls"
                                    if evidence_first
                                    else "staged-registry-rotation"
                                )

                                assert owner_stage == [
                                    expected_stage
                                ]

                                passed(
                                    label
                                    + " OWNER TRANSACTION HELD"
                                )

                                # WAL readers must not observe
                                # uncommitted changes.

                                assert snapshot(observer) == baseline

                                passed(
                                    label
                                    + " UNCOMMITTED STATE INVISIBLE"
                                )

                                if evidence_first:

                                    second_future = pool.submit(
                                        rotate_registry
                                    )

                                else:

                                    second_future = pool.submit(
                                        commit_evidence
                                    )

                                assert contender_attempted.wait(
                                    timeout=5
                                )

                                assert len(owner_thread_ids) == 1
                                assert len(contender_thread_ids) == 1

                                assert (
                                    owner_thread_ids[0]
                                    != contender_thread_ids[0]
                                )

                                # The contender cannot complete
                                # while the owner holds the lock.

                                assert not contender_done.wait(
                                    timeout=0.15
                                )

                                assert not owner_done.is_set()

                                # Independently probe the same
                                # SQLite writer lock with zero wait.

                                observer.db.execute(
                                    "PRAGMA busy_timeout=0"
                                )

                                try:

                                    with pytest.raises(
                                        sqlite3.OperationalError
                                    ) as err:

                                        observer.db.execute(
                                            "BEGIN IMMEDIATE"
                                        )

                                    assert (
                                        err.value.sqlite_errorcode
                                        & 0xFF
                                    ) == sqlite3.SQLITE_BUSY

                                finally:

                                    if observer.db.in_transaction:
                                        observer.db.execute(
                                            "ROLLBACK"
                                        )

                                    observer.db.execute(
                                        "PRAGMA busy_timeout=15000"
                                    )

                                assert snapshot(observer) == baseline
                                assert not contender_done.is_set()

                                passed(
                                    label
                                    + " SQLITE WRITER CONTENTION VERIFIED"
                                )

                            finally:

                                # Always release the worker before
                                # the executor joins its threads.

                                release_owner.set()

                            first_result = first_future.result(
                                timeout=20
                            )

                            if evidence_first:

                                receipt = first_result

                                assert isinstance(receipt, dict)
                                assert receipt["registry_revision"] == 1

                                assert second_future.result(
                                    timeout=20
                                ) is True

                                passed(
                                    label
                                    + " BOTH OPERATIONS COMMIT"
                                )

                            else:

                                assert first_result is True

                                with pytest.raises(
                                    ContractError,
                                    match=(
                                        "independent registry "
                                        "verification failed"
                                    ),
                                ):

                                    second_future.result(timeout=20)

                                receipt = None

                                passed(
                                    label
                                    + " STALE EVIDENCE REJECTED"
                                )

                finally:

                    release_owner.set()

                    owner.db.set_trace_callback(None)
                    contender.db.set_trace_callback(None)

                assert evidence_done.is_set()
                assert rotation_done.is_set()

                def commands(statements):

                    return [
                        item.strip().upper()
                        for item in statements
                    ]

                owner_commands = commands(owner_trace)
                contender_commands = commands(contender_trace)

                assert owner_commands.count(
                    "BEGIN IMMEDIATE"
                ) == 1

                assert owner_commands.count("COMMIT") == 1
                assert "ROLLBACK" not in owner_commands

                assert contender_commands.count(
                    "BEGIN IMMEDIATE"
                ) == 1

                if evidence_first:

                    assert contender_commands.count(
                        "COMMIT"
                    ) == 1

                    assert "ROLLBACK" not in contender_commands

                else:

                    assert contender_commands.count(
                        "ROLLBACK"
                    ) == 1

                    assert "COMMIT" not in contender_commands

                passed(label + " TRANSACTION OUTCOMES VERIFIED")

                assert observer.m1_read_registry_state() == target2

                assert observer.m1_read_circuit_breaker() == (
                    breaker_target
                )

                passed(label + " GOVERNANCE HIGH WATER PRESERVED")

                if evidence_first:

                    assert counts(observer) == (
                        n, 1, 1, n
                    )

                    assert observer.m1_read_checkpoints() == target

                else:

                    assert counts(observer) == (0, 0, 0, 0)
                    assert observer.m1_read_checkpoints() == {}

                final_state = snapshot(observer)

                assert snapshot(evidence) == final_state
                assert snapshot(rotation) == final_state

                passed(label + " EXACT ATOMIC DURABLE STATE")

                if evidence_first:

                    assert observer.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(
                        ContractError,
                        match="independent registry verification failed",
                    ):

                        observer.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(observer) == final_state
                assert not observer.db.in_transaction

                passed(label + " RECOVERY OR STALE REJECTION VERIFIED")

                for store in (evidence, rotation, observer):

                    assert not store.db.in_transaction

                    assert store.db.execute(
                        "SELECT COUNT(*) FROM witness_state"
                    ).fetchone()[0] == 0

                    assert store.db.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()[0] == "ok"

                passed(label + " INTEGRITY AND NAMESPACE VERIFIED")

            reopened = SQLiteWitness(str(path))

            try:

                assert snapshot(reopened) == final_state

                if evidence_first:

                    assert reopened.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(ContractError):

                        reopened.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(reopened) == final_state
                assert not reopened.db.in_transaction

            finally:

                close(reopened)

            passed(label + " DURABLE REOPEN VERIFIED")

            path.unlink()

            assert not path.exists()

            passed(label + " TEMPORARY DATABASE REMOVED")

        run_scenario(True)
        run_scenario(False)

        assert proposal.payload["proposal_state"] == (
            "proposed_only"
        )

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):

            assert proposal.payload[field] is None

        passed("PROPOSAL ONLY INVARIANTS PRESERVED")

    assert len(checks) == 26

    print(
        "PATCH 10E.13B CONCURRENT REGISTRY ROTATION: "
        "26/26 PASS"
    )


def test_m1_s2_concurrent_breaker_evidence_commit(rig, tmp_path):
    import threading
    import sqlite3
    from contextlib import ExitStack
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import asdict, replace
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    monitor = rig["monitor"]
    registry1 = monitor.trust_registry
    manifest1 = registry1.export_signed_manifest()
    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    opened = make_breaker(
        rig,
        state="open",
        version=breaker.version + 1,
        changed_at=NOW,
        previous=breaker.digest,
    )

    def registry_target(registry):
        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    target1 = registry_target(registry1)

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    opened_target = {
        "version": opened.version,
        "digest": opened.digest,
        "payload": opened.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):
        checks.append(label)
        print("PASS " + str(len(checks)) + ": " + label)

    def counts(store):
        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def snapshot(store):
        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def close(store):
        if store.db.in_transaction:
            store.db.execute("ROLLBACK")
        store.db.close()

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:
            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest1,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        n = len(target)

        assert n >= 2
        assert breaker.state == "closed"
        assert opened.state == "open"
        assert opened.version == breaker.version + 1
        assert opened.previous_digest == breaker.digest

        passed("REAL SIGNED PROPOSAL AND OPEN BREAKER PREPARED")

        def run_scenario(evidence_first):

            label = (
                "EVIDENCE FIRST"
                if evidence_first
                else "OPEN FIRST"
            )

            filename = (
                "breaker-evidence-first.sqlite3"
                if evidence_first
                else "breaker-open-first.sqlite3"
            )

            path = tmp_path / filename

            assert not path.exists()
            assert path.resolve().parent == tmp_path.resolve()

            with ExitStack() as cleanup:

                evidence = SQLiteWitness(str(path))
                cleanup.callback(close, evidence)

                assert evidence.m1_compare_and_set_signed_registry(
                    None,
                    target1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert evidence.m1_compare_and_set_signed_circuit_breaker(
                    None,
                    breaker_target,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                breaker_writer = SQLiteWitness(str(path))
                cleanup.callback(close, breaker_writer)

                observer = SQLiteWitness(str(path))
                cleanup.callback(close, observer)

                assert evidence.db is not breaker_writer.db
                assert evidence.lock is not breaker_writer.lock

                for store in (evidence, breaker_writer, observer):

                    assert store.db.execute(
                        "PRAGMA journal_mode"
                    ).fetchone()[0].lower() == "wal"

                    assert store.db.execute(
                        "PRAGMA synchronous"
                    ).fetchone()[0] == 2

                    assert store.db.execute(
                        "PRAGMA busy_timeout"
                    ).fetchone()[0] == 15000

                    assert counts(store) == (0, 0, 0, 0)
                    assert store.m1_read_registry_state() == target1
                    assert store.m1_read_circuit_breaker() == breaker_target
                    assert not store.db.in_transaction

                passed(label + " INDEPENDENT CONNECTIONS VERIFIED")

                baseline = snapshot(observer)

                owner_ready = threading.Event()
                contender_attempted = threading.Event()
                release_owner = threading.Event()

                evidence_done = threading.Event()
                breaker_done = threading.Event()

                owner = evidence if evidence_first else breaker_writer
                contender = breaker_writer if evidence_first else evidence

                owner_trace = []
                contender_trace = []
                owner_stage = []

                owner_thread_ids = []
                contender_thread_ids = []

                original_controls = (
                    evidence._m1_verify_evidence_commit_controls_locked
                )

                original_breaker_cas = (
                    breaker_writer._m1_circuit_breaker_cas_locked
                )

                def pause_owner():

                    assert owner.db.in_transaction

                    owner_thread_ids.append(
                        threading.get_ident()
                    )

                    owner_ready.set()

                    if not release_owner.wait(timeout=10):
                        raise AssertionError(
                            "OWNER RELEASE TIMEOUT"
                        )

                def held_controls(**kwargs):

                    result = original_controls(**kwargs)

                    assert counts(evidence) == (0, 0, 0, 0)

                    owner_stage.append(
                        "verified-evidence-controls"
                    )

                    pause_owner()

                    return result

                def held_breaker(*args, **kwargs):

                    result = original_breaker_cas(
                        *args,
                        **kwargs,
                    )

                    assert result is True

                    assert breaker_writer.m1_read_circuit_breaker() == (
                        opened_target
                    )

                    assert breaker_writer.m1_read_registry_state() == target1

                    owner_stage.append(
                        "staged-breaker-open"
                    )

                    pause_owner()

                    return result

                def trace_owner(statement):

                    owner_trace.append(statement)

                def trace_contender(statement):

                    contender_trace.append(statement)

                    if statement.strip().upper() == "BEGIN IMMEDIATE":

                        contender_thread_ids.append(
                            threading.get_ident()
                        )

                        contender_attempted.set()

                def commit_evidence():

                    try:
                        return evidence.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                    finally:
                        evidence_done.set()

                def open_breaker():

                    try:
                        return breaker_writer.m1_compare_and_set_signed_circuit_breaker(
                            breaker_target,
                            opened_target,
                            signed_manifest=manifest1,
                            **root_config,
                        )

                    finally:
                        breaker_done.set()

                owner.db.set_trace_callback(trace_owner)
                contender.db.set_trace_callback(trace_contender)

                owner_done = (
                    evidence_done
                    if evidence_first
                    else breaker_done
                )

                contender_done = (
                    breaker_done
                    if evidence_first
                    else evidence_done
                )

                try:

                    if evidence_first:
                        gate_patch = patch.object(
                            evidence,
                            "_m1_verify_evidence_commit_controls_locked",
                            side_effect=held_controls,
                        )
                    else:
                        gate_patch = patch.object(
                            breaker_writer,
                            "_m1_circuit_breaker_cas_locked",
                            side_effect=held_breaker,
                        )

                    with gate_patch:

                        with ThreadPoolExecutor(
                            max_workers=2
                        ) as pool:

                            try:

                                if evidence_first:

                                    first_future = pool.submit(
                                        commit_evidence
                                    )

                                else:

                                    first_future = pool.submit(
                                        open_breaker
                                    )

                                assert owner_ready.wait(timeout=5)
                                assert not owner_done.is_set()

                                expected_stage = (
                                    "verified-evidence-controls"
                                    if evidence_first
                                    else "staged-breaker-open"
                                )

                                assert owner_stage == [
                                    expected_stage
                                ]

                                passed(
                                    label
                                    + " OWNER TRANSACTION HELD"
                                )

                                # WAL readers must not observe
                                # uncommitted changes.

                                assert snapshot(observer) == baseline

                                passed(
                                    label
                                    + " UNCOMMITTED STATE INVISIBLE"
                                )

                                if evidence_first:

                                    second_future = pool.submit(
                                        open_breaker
                                    )

                                else:

                                    second_future = pool.submit(
                                        commit_evidence
                                    )

                                assert contender_attempted.wait(
                                    timeout=5
                                )

                                assert len(owner_thread_ids) == 1
                                assert len(contender_thread_ids) == 1

                                assert (
                                    owner_thread_ids[0]
                                    != contender_thread_ids[0]
                                )

                                # The contender cannot complete
                                # while the owner holds the lock.

                                assert not contender_done.wait(
                                    timeout=0.15
                                )

                                assert not owner_done.is_set()

                                # Independently probe the same
                                # SQLite writer lock with zero wait.

                                observer.db.execute(
                                    "PRAGMA busy_timeout=0"
                                )

                                try:

                                    with pytest.raises(
                                        sqlite3.OperationalError
                                    ) as err:

                                        observer.db.execute(
                                            "BEGIN IMMEDIATE"
                                        )

                                    assert (
                                        err.value.sqlite_errorcode
                                        & 0xFF
                                    ) == sqlite3.SQLITE_BUSY

                                finally:

                                    if observer.db.in_transaction:
                                        observer.db.execute(
                                            "ROLLBACK"
                                        )

                                    observer.db.execute(
                                        "PRAGMA busy_timeout=15000"
                                    )

                                assert snapshot(observer) == baseline
                                assert not contender_done.is_set()

                                passed(
                                    label
                                    + " SQLITE WRITER CONTENTION VERIFIED"
                                )

                            finally:

                                # Always release the worker before
                                # the executor joins its threads.

                                release_owner.set()

                            first_result = first_future.result(
                                timeout=20
                            )

                            if evidence_first:

                                receipt = first_result

                                assert isinstance(receipt, dict)
                                assert receipt["registry_revision"] == 1
                                assert receipt["breaker_version"] == breaker.version
                                assert receipt["breaker_digest"] == breaker.digest

                                assert second_future.result(
                                    timeout=20
                                ) is True

                                passed(
                                    label
                                    + " BOTH OPERATIONS COMMIT"
                                )

                            else:

                                assert first_result is True

                                with pytest.raises(
                                    ContractError,
                                    match=(
                                        "breaker differs from "
                                        "current witness state"
                                    ),
                                ):

                                    second_future.result(timeout=20)

                                receipt = None

                                passed(
                                    label
                                    + " STALE EVIDENCE REJECTED"
                                )

                finally:

                    release_owner.set()

                    owner.db.set_trace_callback(None)
                    contender.db.set_trace_callback(None)

                assert evidence_done.is_set()
                assert breaker_done.is_set()

                def commands(statements):

                    return [
                        item.strip().upper()
                        for item in statements
                    ]

                owner_commands = commands(owner_trace)
                contender_commands = commands(contender_trace)

                assert owner_commands.count(
                    "BEGIN IMMEDIATE"
                ) == 1

                assert owner_commands.count("COMMIT") == 1
                assert "ROLLBACK" not in owner_commands

                assert contender_commands.count(
                    "BEGIN IMMEDIATE"
                ) == 1

                if evidence_first:

                    assert contender_commands.count(
                        "COMMIT"
                    ) == 1

                    assert "ROLLBACK" not in contender_commands

                else:

                    assert contender_commands.count(
                        "ROLLBACK"
                    ) == 1

                    assert "COMMIT" not in contender_commands

                passed(label + " TRANSACTION OUTCOMES VERIFIED")

                assert observer.m1_read_registry_state() == target1

                assert observer.m1_read_circuit_breaker() == (
                    opened_target
                )

                assert opened_target["payload"]["state"] == "open"

                passed(label + " OPEN BREAKER HIGH WATER PRESERVED")

                if evidence_first:

                    assert counts(observer) == (
                        n, 1, 1, n
                    )

                    assert observer.m1_read_checkpoints() == target

                else:

                    assert counts(observer) == (0, 0, 0, 0)
                    assert observer.m1_read_checkpoints() == {}

                final_state = snapshot(observer)

                assert snapshot(evidence) == final_state
                assert snapshot(breaker_writer) == final_state

                passed(label + " EXACT ATOMIC DURABLE STATE")

                if evidence_first:

                    assert observer.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(
                        ContractError,
                        match="breaker differs from current witness state",
                    ):

                        observer.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(observer) == final_state
                assert not observer.db.in_transaction

                passed(label + " RECOVERY OR STALE REJECTION VERIFIED")

                for store in (evidence, breaker_writer, observer):

                    assert not store.db.in_transaction

                    assert store.db.execute(
                        "SELECT COUNT(*) FROM witness_state"
                    ).fetchone()[0] == 0

                    assert store.db.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()[0] == "ok"

                passed(label + " INTEGRITY AND NAMESPACE VERIFIED")

            reopened = SQLiteWitness(str(path))

            try:

                assert snapshot(reopened) == final_state

                if evidence_first:

                    assert reopened.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(ContractError):

                        reopened.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(reopened) == final_state
                assert not reopened.db.in_transaction

            finally:

                close(reopened)

            passed(label + " DURABLE REOPEN VERIFIED")

            path.unlink()

            assert not path.exists()

            passed(label + " TEMPORARY DATABASE REMOVED")

        run_scenario(True)
        run_scenario(False)

        assert proposal.payload["proposal_state"] == (
            "proposed_only"
        )

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):

            assert proposal.payload[field] is None

        passed("PROPOSAL ONLY INVARIANTS PRESERVED")

    assert len(checks) == 26

    print(
        "PATCH 10E.14B CONCURRENT BREAKER OPEN: "
        "26/26 PASS"
    )


def _m1_s2_cross_process_worker(
    database,
    operation,
    kwargs,
    fixture_now,
    hold,
    initialized,
    start,
    attempted,
    held,
    release,
    done,
    channel,
):
    import os
    from unittest.mock import patch
    from pathlib import Path

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    store = None
    statements = []

    try:
        path = Path(database)

        assert path.is_file()
        assert path.name.startswith("m1-cross-process-")

        with patch("time.time", return_value=fixture_now):

            store = SQLiteWitness(str(path))

            assert store.db.execute(
                "PRAGMA journal_mode"
            ).fetchone()[0].lower() == "wal"

            assert store.db.execute(
                "PRAGMA synchronous"
            ).fetchone()[0] == 2

            assert store.db.execute(
                "PRAGMA busy_timeout"
            ).fetchone()[0] == 15000

            methods = {
                "evidence": (
                    "m1_commit_control_bound_evidence_batch",
                    "_m1_compare_and_advance_batch_locked",
                ),
                "registry": (
                    "m1_compare_and_set_signed_registry",
                    "_m1_registry_cas_locked",
                ),
                "breaker": (
                    "m1_compare_and_set_signed_circuit_breaker",
                    "_m1_circuit_breaker_cas_locked",
                ),
            }

            method_name, gate_name = methods[operation]

            original = getattr(store, gate_name)

            def pause_after_cas(*args, **kw):

                result = original(*args, **kw)

                assert result is True
                assert store.db.in_transaction

                if hold:

                    held.set()

                    if not release.wait(timeout=12):
                        raise AssertionError(
                            "CROSS PROCESS RELEASE TIMEOUT"
                        )

                return result

            def trace(statement):

                command = statement.strip().upper()

                statements.append(
                    command.split()[0]
                )

                if command == "BEGIN IMMEDIATE":
                    attempted.set()

            store.db.set_trace_callback(trace)

            initialized.set()

            if not start.wait(timeout=30):
                raise AssertionError(
                    "CROSS PROCESS START TIMEOUT"
                )

            with patch.object(
                store,
                gate_name,
                side_effect=pause_after_cas,
            ):

                try:

                    result = getattr(
                        store, method_name
                    )(**kwargs)

                    outcome = {
                        "status": "ok",
                        "result": result,
                    }

                except ContractError as exc:

                    outcome = {
                        "status": "rejected",
                        "message": str(exc),
                    }

            assert not store.db.in_transaction

            outcome.update({
                "pid": os.getpid(),
                "operation": operation,
                "commands": statements,
            })

            store.db.set_trace_callback(None)
            store.db.close()
            store = None

            channel.send(outcome)

    except BaseException as exc:

        import traceback

        channel.send({
            "status": "unexpected_error",
            "pid": os.getpid(),
            "operation": operation,
            "message": repr(exc),
            "traceback": traceback.format_exc(),
        })

        raise

    finally:

        if store is not None:

            store.db.set_trace_callback(None)

            if store.db.in_transaction:
                store.db.execute("ROLLBACK")

            store.db.close()

        done.set()
        channel.close()


def test_m1_s2_cross_process_governance_atomicity(rig, tmp_path):
    import os
    import sqlite3
    import multiprocessing
    from dataclasses import asdict, replace
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    context = multiprocessing.get_context("spawn")

    monitor = rig["monitor"]
    registry1 = monitor.trust_registry
    manifest1 = registry1.export_signed_manifest()

    breaker1 = make_breaker(rig)

    breaker2 = make_breaker(
        rig,
        state="open",
        version=breaker1.version + 1,
        changed_at=NOW,
        previous=breaker1.digest,
    )

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    governance_private = [
        *rig["governance_private"],
        Ed25519PrivateKey.generate(),
    ]

    records = make_governance_records(
        governance_private
    )

    rotated = [
        records[0],
        replace(records[1], status="revoked"),
        records[2],
    ]

    manifest2, registry2 = make_registry_manifest(
        rig["records"],
        rig["root_key"],
        governance_keys=rotated,
        revision=2,
        previous=registry1.manifest_digest,
    )

    def registry_target(registry):

        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    def breaker_target(breaker):

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    r1 = registry_target(registry1)
    r2 = registry_target(registry2)

    b1 = breaker_target(breaker1)
    b2 = breaker_target(breaker2)

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def snapshot(store):

        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def close(store):

        if store.db.in_transaction:
            store.db.execute("ROLLBACK")

        store.db.close()

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker1,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest1,
            "signed_breaker": breaker1.as_record(),
            **root_config,
        }

        requests = {
            "evidence": request,
            "registry": {
                "expected": r1,
                "target": r2,
                "signed_manifest": manifest2,
                **root_config,
            },
            "breaker": {
                "expected": b1,
                "target": b2,
                "signed_manifest": manifest1,
                **root_config,
            },
        }

        # Ensure only JSON-compatible public request material
        # can be passed into the spawned worker processes.

        requests = json.loads(
            json.dumps(requests, sort_keys=True)
        )

        n = len(target)

        assert n >= 2

        passed("SIGNED SYNTHETIC REQUESTS PREPARED")

        def scenario(control, evidence_first):

            label = (
                control.upper()
                + " / "
                + (
                    "EVIDENCE FIRST"
                    if evidence_first
                    else "CONTROL FIRST"
                )
            )

            path = tmp_path / (
                "m1-cross-process-"
                + control
                + "-"
                + str(int(evidence_first))
                + ".sqlite3"
            )

            assert not path.exists()
            assert path.resolve().parent == tmp_path.resolve()

            observer = SQLiteWitness(str(path))

            workers = []

            try:

                assert observer.m1_compare_and_set_signed_registry(
                    None,
                    r1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert observer.m1_compare_and_set_signed_circuit_breaker(
                    None,
                    b1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                baseline = snapshot(observer)

                assert tuple(map(len, baseline[0])) == (
                    0, 0, 0, 0
                )

                def create_worker(operation, hold):

                    recv, send = context.Pipe(
                        duplex=False
                    )

                    initialized = context.Event()
                    start = context.Event()
                    attempted = context.Event()
                    held = context.Event()
                    release = context.Event()
                    done = context.Event()

                    process = context.Process(
                        target=_m1_s2_cross_process_worker,
                        args=(
                            str(path),
                            operation,
                            requests[operation],
                            NOW,
                            hold,
                            initialized,
                            start,
                            attempted,
                            held,
                            release,
                            done,
                            send,
                        ),
                        name="m1-test-" + operation,
                    )

                    worker = {
                        "process": process,
                        "recv": recv,
                        "send": send,
                        "initialized": initialized,
                        "start": start,
                        "attempted": attempted,
                        "held": held,
                        "release": release,
                        "done": done,
                    }

                    workers.append(worker)

                    process.start()
                    send.close()

                    return worker

                owner_op = (
                    "evidence" if evidence_first else control
                )

                contender_op = (
                    control if evidence_first else "evidence"
                )

                owner = create_worker(owner_op, True)

                contender = create_worker(
                    contender_op, False
                )

                for worker in workers:

                    assert worker["initialized"].wait(
                        timeout=25
                    )

                    assert worker["process"].is_alive()

                pids = {
                    os.getpid(),
                    owner["process"].pid,
                    contender["process"].pid,
                }

                assert len(pids) == 3

                passed(label + " THREE DISTINCT PIDS")

                owner["start"].set()

                assert owner["held"].wait(timeout=8)
                assert owner["attempted"].is_set()
                assert not owner["done"].is_set()

                passed(label + " OWNER CAS STAGED")

                assert snapshot(observer) == baseline

                passed(label + " UNCOMMITTED WRITES INVISIBLE")

                contender["start"].set()

                assert contender["attempted"].wait(
                    timeout=5
                )

                assert not contender["done"].wait(
                    timeout=0.15
                )

                assert not owner["done"].is_set()

                observer.db.execute(
                    "PRAGMA busy_timeout=0"
                )

                try:

                    with pytest.raises(
                        sqlite3.OperationalError
                    ) as exc:

                        observer.db.execute(
                            "BEGIN IMMEDIATE"
                        )

                    assert (
                        exc.value.sqlite_errorcode
                        & 0xFF
                    ) == sqlite3.SQLITE_BUSY

                finally:

                    if observer.db.in_transaction:
                        observer.db.execute("ROLLBACK")

                    observer.db.execute(
                        "PRAGMA busy_timeout=15000"
                    )

                assert snapshot(observer) == baseline

                assert not contender["done"].is_set()

                passed(label + " OS WRITER CONTENTION VERIFIED")

                owner["release"].set()

                def receive(worker):

                    assert worker["recv"].poll(
                        timeout=25
                    ), "WORKER RESULT TIMEOUT"

                    result = worker["recv"].recv()

                    worker["process"].join(timeout=10)

                    assert worker["process"].exitcode == 0, result

                    assert result["pid"] == (
                        worker["process"].pid
                    )

                    assert result["status"] in (
                        "ok", "rejected"
                    ), result

                    return result

                first = receive(owner)
                second = receive(contender)

                assert first["operation"] == owner_op
                assert second["operation"] == contender_op

                assert first["status"] == "ok"

                assert first["commands"].count(
                    "BEGIN"
                ) == 1

                assert first["commands"].count(
                    "COMMIT"
                ) == 1

                assert "ROLLBACK" not in first["commands"]

                assert second["commands"].count(
                    "BEGIN"
                ) == 1

                if evidence_first:

                    receipt = first["result"]

                    assert isinstance(receipt, dict)

                    assert receipt["registry_revision"] == 1
                    assert receipt["breaker_version"] == 1

                    assert second["status"] == "ok"
                    assert second["result"] is True

                    assert second["commands"].count(
                        "COMMIT"
                    ) == 1

                    assert "ROLLBACK" not in second["commands"]

                else:

                    receipt = None

                    assert first["result"] is True

                    assert second["status"] == "rejected"

                    message = (
                        "independent registry verification failed"
                        if control == "registry"
                        else "breaker differs from current witness state"
                    )

                    assert message in second["message"]

                    assert second["commands"].count(
                        "ROLLBACK"
                    ) == 1

                    assert "COMMIT" not in second["commands"]

                passed(label + " EXACT TRANSACTION OUTCOMES")

                assert observer.m1_read_registry_state() == (
                    r2 if control == "registry" else r1
                )

                assert observer.m1_read_circuit_breaker() == (
                    b2 if control == "breaker" else b1
                )

                passed(label + " GOVERNANCE HIGH WATER VERIFIED")

                final_state = snapshot(observer)

                wanted_counts = (
                    (n, 1, 1, n)
                    if evidence_first
                    else (0, 0, 0, 0)
                )

                assert tuple(
                    map(len, final_state[0])
                ) == wanted_counts

                assert observer.m1_read_checkpoints() == (
                    target if evidence_first else {}
                )

                passed(label + " FOUR COMPONENT ATOMIC STATE")

                if evidence_first:

                    assert observer.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(
                        ContractError,
                        match=message,
                    ):

                        observer.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(observer) == final_state

                passed(label + " RECOVERY OR STALE REJECTION")

                assert not observer.db.in_transaction

                assert observer.db.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0] == "ok"

                assert observer.db.execute(
                    "SELECT COUNT(*) FROM witness_state"
                ).fetchone()[0] == 0

                passed(label + " INTEGRITY AND NAMESPACE")

            finally:

                # Only test-owned process handles may be
                # released or terminated by this cleanup.

                for worker in workers:

                    worker["release"].set()
                    worker["start"].set()

                try:

                    for worker in workers:

                        process = worker["process"]

                        if process.pid is not None:

                            process.join(timeout=3)

                            if process.is_alive():
                                process.terminate()
                                process.join(timeout=10)

                            if process.is_alive():
                                process.kill()
                                process.join(timeout=10)

                            assert not process.is_alive()

                        process.close()

                finally:

                    for worker in workers:

                        worker["recv"].close()
                        worker["send"].close()

                    close(observer)

            reopened = SQLiteWitness(str(path))

            try:

                assert snapshot(reopened) == final_state

                if evidence_first:

                    assert reopened.m1_commit_control_bound_evidence_batch(
                        **request
                    ) == receipt

                else:

                    with pytest.raises(
                        ContractError,
                        match=message,
                    ):

                        reopened.m1_commit_control_bound_evidence_batch(
                            **request
                        )

                assert snapshot(reopened) == final_state

                assert not reopened.db.in_transaction

                assert reopened.db.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0] == "ok"

            finally:

                close(reopened)

            passed(label + " DURABLE REOPEN VERIFIED")

            path.unlink()

            assert not path.exists()

            passed(label + " TEMPORARY DATABASE REMOVED")

        for control in ("registry", "breaker"):

            scenario(control, True)
            scenario(control, False)

        assert proposal.payload["proposal_state"] == (
            "proposed_only"
        )

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):

            assert proposal.payload[field] is None

        passed("PROPOSAL ONLY INVARIANTS PRESERVED")

    assert len(checks) == 46

    print(
        "PATCH 10E.15B CROSS PROCESS ATOMICITY: "
        "46/46 PASS"
    )


def _m1_s2_precommit_crash_worker(
    database,
    request,
    fixture_now,
    crash_stage,
    parent_pid,
    channel,
):
    import os
    from pathlib import Path
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import SQLiteWitness

    assert os.getpid() != parent_pid

    path = Path(database)

    assert path.is_file()
    assert path.name.startswith("m1-precommit-crash-")

    allowed = {
        "after_begin",
        "after_cas",
        "after_receipt",
        "after_archive",
        "after_first_history",
        "before_commit",
    }

    assert crash_stage in allowed

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    with patch("time.time", return_value=fixture_now):

        store = SQLiteWitness(str(path))
        connection = store.db

        assert connection.execute(
            "PRAGMA journal_mode"
        ).fetchone()[0].lower() == "wal"

        assert connection.execute(
            "PRAGMA synchronous"
        ).fetchone()[0] == 2

        def crash(stage):

            if stage != crash_stage:
                return

            assert connection.in_transaction

            counts = tuple(
                connection.execute(
                    "SELECT COUNT(*) FROM " + table
                ).fetchone()[0]
                for table in tables
            )

            channel.send({
                "stage": stage,
                "pid": os.getpid(),
                "counts": counts,
                "in_transaction": True,
                "committed": False,
            })

            # Intentional abrupt exit of this disposable worker.
            # No Python finally blocks or SQLite close calls.
            os._exit(73)

        class CrashConnection:

            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, sql, *args, **kwargs):

                normalized = " ".join(
                    sql.strip().upper().split()
                )

                if normalized == "COMMIT":
                    crash("before_commit")

                result = connection.execute(
                    sql, *args, **kwargs
                )

                if normalized == "BEGIN IMMEDIATE":

                    crash("after_begin")

                elif normalized.startswith(
                    "INSERT INTO M1_EVIDENCE_COMMIT_RECEIPTS"
                ):

                    crash("after_receipt")

                elif normalized.startswith(
                    "INSERT INTO M1_EVIDENCE_COMMIT_REQUESTS"
                ):

                    crash("after_archive")

                elif normalized.startswith(
                    "INSERT INTO M1_EVIDENCE_COMMIT_HISTORY"
                ):

                    crash("after_first_history")

                return result

        original_cas = (
            store._m1_compare_and_advance_batch_locked
        )

        def crash_after_cas(*args, **kwargs):

            result = original_cas(*args, **kwargs)

            assert result is True

            crash("after_cas")

            return result

        store.db = CrashConnection()

        try:

            with patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                side_effect=crash_after_cas,
            ):

                store.m1_commit_control_bound_evidence_batch(
                    **request
                )

            raise AssertionError(
                "EXPECTED CRASH POINT NOT REACHED"
            )

        finally:

            # Reached only if the intended crash did not occur.
            if connection.in_transaction:
                connection.execute("ROLLBACK")

            connection.close()
            channel.close()


def test_m1_s2_precommit_process_crash_recovery(rig, tmp_path):
    import os
    import multiprocessing
    from dataclasses import asdict
    from contextlib import closing
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import SQLiteWitness

    context = multiprocessing.get_context("spawn")

    monitor = rig["monitor"]
    registry = monitor.trust_registry
    manifest = registry.export_signed_manifest()

    breaker = make_breaker(rig)

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    registry_target = {
        "revision": registry.revision,
        "digest": registry.manifest_digest,
        "root_fingerprint": registry.root_fingerprint,
        "previous_digest": registry.previous_digest,
    }

    breaker_target = {
        "version": breaker.version,
        "digest": breaker.digest,
        "payload": breaker.as_record(),
    }

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def counts(store):

        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def snapshot(store):

        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def verify_integrity(store):

        assert not store.db.in_transaction

        assert store.db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

        assert store.db.execute(
            "SELECT COUNT(*) FROM witness_state"
        ).fetchone()[0] == 0

    with patch("time.time", return_value=NOW):

        proposal = monitor.propose(
            rig["candidate"],
            make_envelopes(rig),
            circuit_breaker=breaker,
            now=NOW,
        )

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest,
            "signed_breaker": breaker.as_record(),
            **root_config,
        }

        request = json.loads(
            json.dumps(request, sort_keys=True)
        )

        n = len(target)

        assert n >= 2
        assert all(value is None for value in expected.values())

        passed("SIGNED SYNTHETIC GENESIS REQUEST PREPARED")

        scenarios = (
            ("after_begin", (0, 0, 0, 0)),
            ("after_cas", (n, 0, 0, 0)),
            ("after_receipt", (n, 1, 0, 0)),
            ("after_archive", (n, 1, 1, 0)),
            ("after_first_history", (n, 1, 1, 1)),
            ("before_commit", (n, 1, 1, n)),
        )

        for stage, staged_counts in scenarios:

            label = stage.upper()

            path = tmp_path / (
                "m1-precommit-crash-"
                + stage + ".sqlite3"
            )

            assert not path.exists()
            assert path.resolve().parent == tmp_path.resolve()

            store = SQLiteWitness(str(path))

            with closing(store.db):

                assert store.m1_compare_and_set_signed_registry(
                    None,
                    registry_target,
                    signed_manifest=manifest,
                    **root_config,
                ) is True

                assert store.m1_compare_and_set_signed_circuit_breaker(
                    None,
                    breaker_target,
                    signed_manifest=manifest,
                    **root_config,
                ) is True

                assert counts(store) == (0, 0, 0, 0)

                verify_integrity(store)

                baseline = snapshot(store)

            passed(label + " CLEAN SIGNED BASELINE")

            recv, send = context.Pipe(duplex=False)

            process = context.Process(
                target=_m1_s2_precommit_crash_worker,
                args=(
                    str(path),
                    request,
                    NOW,
                    stage,
                    os.getpid(),
                    send,
                ),
                name="m1-test-crash-" + stage,
            )

            try:

                process.start()
                send.close()

                assert process.pid != os.getpid()

                assert recv.poll(timeout=25), (
                    "CRASH STAGE REPORT TIMEOUT: " + stage
                )

                report = recv.recv()

                assert report == {
                    "stage": stage,
                    "pid": process.pid,
                    "counts": staged_counts,
                    "in_transaction": True,
                    "committed": False,
                }

                passed(label + " EXACT STAGED WRITES VERIFIED")

                process.join(timeout=15)

                assert process.exitcode == 73
                assert not process.is_alive()

                passed(label + " ABRUPT CHILD EXIT VERIFIED")

            finally:

                try:

                    if process.pid is not None:

                        if process.is_alive():
                            process.terminate()
                            process.join(timeout=10)

                        if process.is_alive():
                            process.kill()
                            process.join(timeout=10)

                        assert not process.is_alive()

                    process.close()

                finally:

                    recv.close()
                    send.close()

            recovered = SQLiteWitness(str(path))

            with closing(recovered.db):

                assert counts(recovered) == (0, 0, 0, 0)

                assert recovered.m1_read_checkpoints() == {}

                assert snapshot(recovered) == baseline

                passed(label + " COMPLETE DURABLE ROLLBACK")

                assert recovered.m1_read_registry_state() == (
                    registry_target
                )

                assert recovered.m1_read_circuit_breaker() == (
                    breaker_target
                )

                verify_integrity(recovered)

                passed(label + " GOVERNANCE AND INTEGRITY PRESERVED")

                # A fresh real commit must succeed after the
                # crashed transaction has been discarded.

                receipt = (
                    recovered.m1_commit_control_bound_evidence_batch(
                        **request
                    )
                )

                assert receipt["proposal_hash"] == (
                    proposal.proposal_hash
                )

                assert receipt["registry_revision"] == registry.revision
                assert receipt["breaker_version"] == breaker.version

                assert counts(recovered) == (n, 1, 1, n)

                assert recovered.m1_read_checkpoints() == target

                verify_integrity(recovered)

                final_state = snapshot(recovered)

                passed(label + " FRESH RETRY COMMITTED EXACTLY ONCE")

                assert recovered.m1_commit_control_bound_evidence_batch(
                    **request
                ) == receipt

                assert snapshot(recovered) == final_state

                passed(label + " IDEMPOTENT RECEIPT RECOVERY")

            reopened = SQLiteWitness(str(path))

            with closing(reopened.db):

                assert snapshot(reopened) == final_state

                assert reopened.m1_commit_control_bound_evidence_batch(
                    **request
                ) == receipt

                assert snapshot(reopened) == final_state

                verify_integrity(reopened)

            passed(label + " DURABLE REOPEN VERIFIED")

            path.unlink()

            assert not path.exists()

            for suffix in ("-wal", "-shm"):

                assert not Path(
                    str(path) + suffix
                ).exists()

            passed(label + " TEMPORARY DATABASE REMOVED")

        assert proposal.payload["proposal_state"] == "proposed_only"

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):

            assert proposal.payload[field] is None

        passed("PROPOSAL ONLY INVARIANTS PRESERVED")

    assert len(checks) == 56

    print(
        "PATCH 10E.16A PRECOMMIT CRASH RECOVERY: "
        "56/56 PASS"
    )


def _m1_s2_postcommit_crash_worker(
    database,
    request,
    fixture_now,
    crash_stage,
    parent_pid,
    channel,
):
    import os
    from pathlib import Path
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import SQLiteWitness

    assert os.getpid() != parent_pid

    path = Path(database)

    assert path.is_file()
    assert path.name.startswith("m1-postcommit-crash-")

    assert crash_stage in (
        "after_sql_commit",
        "before_ack",
    )

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    with patch("time.time", return_value=fixture_now):

        store = SQLiteWitness(str(path))
        connection = store.db

        assert connection.execute(
            "PRAGMA journal_mode"
        ).fetchone()[0].lower() == "wal"

        assert connection.execute(
            "PRAGMA synchronous"
        ).fetchone()[0] == 2

        commit_count = 0

        def crash(stage):

            assert not connection.in_transaction
            assert commit_count == 1

            counts = tuple(
                connection.execute(
                    "SELECT COUNT(*) FROM " + table
                ).fetchone()[0]
                for table in tables
            )

            # Test instrumentation only.
            # Never send the actual receipt to the parent.

            channel.send({
                "stage": stage,
                "pid": os.getpid(),
                "counts": counts,
                "in_transaction": False,
                "commit_count": commit_count,
                "ack_delivered": False,
            })

            os._exit(74)

        class CrashConnection:

            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, sql, *args, **kwargs):

                nonlocal commit_count

                normalized = " ".join(
                    sql.strip().upper().split()
                )

                result = connection.execute(
                    sql, *args, **kwargs
                )

                if normalized == "COMMIT":

                    commit_count += 1

                    assert not connection.in_transaction

                    if crash_stage == "after_sql_commit":

                        crash("after_sql_commit")

                return result

        store.db = CrashConnection()

        try:

            receipt = (
                store.m1_commit_control_bound_evidence_batch(
                    **request
                )
            )

            assert isinstance(receipt, dict)

            assert receipt["proposal_hash"] == (
                request["proposal_hash"]
            )

            if crash_stage == "before_ack":

                crash("before_ack")

            raise AssertionError(
                "EXPECTED POSTCOMMIT CRASH NOT REACHED"
            )

        finally:

            # Only reached if the intended abrupt exit failed.

            if connection.in_transaction:
                connection.execute("ROLLBACK")

            connection.close()
            channel.close()


def test_m1_s2_postcommit_process_crash_recovery(rig, tmp_path):
    import os
    import multiprocessing
    from pathlib import Path
    from dataclasses import asdict, replace
    from contextlib import closing
    from unittest.mock import patch

    from thronos_regtest_settlement.witness import (
        SQLiteWitness,
        ContractError,
    )

    context = multiprocessing.get_context("spawn")

    monitor = rig["monitor"]
    registry1 = monitor.trust_registry
    manifest1 = registry1.export_signed_manifest()

    breaker1 = make_breaker(rig)

    breaker2 = make_breaker(
        rig,
        state="open",
        version=breaker1.version + 1,
        changed_at=NOW,
        previous=breaker1.digest,
    )

    root_public = rig["root_key"].public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )

    root_config = {
        "root_public_key_b64":
            base64.b64encode(root_public).decode("ascii"),
        "pinned_root_fingerprint":
            hashlib.sha256(root_public).hexdigest(),
    }

    governance_private = [
        *rig["governance_private"],
        Ed25519PrivateKey.generate(),
    ]

    records = make_governance_records(
        governance_private
    )

    rotated = [
        records[0],
        replace(records[1], status="revoked"),
        records[2],
    ]

    manifest2, registry2 = make_registry_manifest(
        rig["records"],
        rig["root_key"],
        governance_keys=rotated,
        revision=2,
        previous=registry1.manifest_digest,
    )

    def registry_target(registry):

        return {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

    def breaker_target(breaker):

        return {
            "version": breaker.version,
            "digest": breaker.digest,
            "payload": breaker.as_record(),
        }

    r1 = registry_target(registry1)
    r2 = registry_target(registry2)

    b1 = breaker_target(breaker1)
    b2 = breaker_target(breaker2)

    tables = (
        "m1_evidence_checkpoints",
        "m1_evidence_commit_receipts",
        "m1_evidence_commit_requests",
        "m1_evidence_commit_history",
    )

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def counts(store):

        return tuple(
            store.db.execute(
                "SELECT COUNT(*) FROM " + table
            ).fetchone()[0]
            for table in tables
        )

    def snapshot(store):

        return (
            tuple(
                tuple(
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM " + table
                        + " ORDER BY rowid"
                    ).fetchall()
                )
                for table in tables
            ),
            store.m1_read_registry_state(),
            store.m1_read_circuit_breaker(),
        )

    def verify_integrity(store):

        assert not store.db.in_transaction

        assert store.db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

        assert store.db.execute(
            "SELECT COUNT(*) FROM witness_state"
        ).fetchone()[0] == 0

    def make_request(proposal):

        expected = {}
        target = {}

        for record in proposal.payload["source_checkpoints"]:

            sid = record["source_id"]

            old = monitor._witness_checkpoint_from_expected(
                record
            )

            new = monitor._witness_checkpoint_from_target(
                record,
                proposal.proposal_hash,
            )

            expected[sid] = (
                None if old is None else asdict(old)
            )

            target[sid] = asdict(new)

        request = {
            "expected": expected,
            "target": target,
            "proposal_hash": proposal.proposal_hash,
            "proposal_payload": proposal.payload,
            "signed_manifest": manifest1,
            "signed_breaker": breaker1.as_record(),
            **root_config,
        }

        return json.loads(
            json.dumps(request, sort_keys=True)
        )

    def recover_exact(store, request, receipt):

        before = snapshot(store)

        with patch.object(
            store,
            "_m1_verify_evidence_commit_controls_locked",
            side_effect=AssertionError(
                "HISTORICAL RECOVERY ENTERED FRESH CONTROLS"
            ),
        ) as controls:

            with patch.object(
                store,
                "_m1_compare_and_advance_batch_locked",
                side_effect=AssertionError(
                    "HISTORICAL RECOVERY ENTERED FRESH CAS"
                ),
            ) as cas:

                recovered = (
                    store.m1_commit_control_bound_evidence_batch(
                        **request
                    )
                )

                assert recovered == receipt

                controls.assert_not_called()
                cas.assert_not_called()

        assert snapshot(store) == before

        assert not store.db.in_transaction

    def reject_stale(store, request, message):

        before = snapshot(store)

        with pytest.raises(
            ContractError,
            match=message,
        ):

            store.m1_commit_control_bound_evidence_batch(
                **request
            )

        assert snapshot(store) == before

        assert not store.db.in_transaction

    with patch("time.time", return_value=NOW):

        first_envelopes = make_envelopes(rig)

        first = monitor.propose(
            rig["candidate"],
            first_envelopes,
            circuit_breaker=breaker1,
            now=NOW,
        )

        request1 = make_request(first)

        next_snapshot = _snapshot()

        next_snapshot["chain"] = {
            "tip_height": 138,
            "tip_hash": "e" * 64,
            "anchor_height": 137,
            "anchor_hash": TIP,
        }

        next_snapshot["outpoint"]["confirmations"] = 7

        next_snapshot["reserve"]["observed_tip_hash"] = (
            "e" * 64
        )

        next_snapshot["accounting"]["observed_tip_hash"] = (
            "e" * 64
        )

        second_envelopes = make_envelopes(
            rig,
            snapshot=next_snapshot,
            sequence=2,
            previous_by_source={
                item.source_id: item.digest
                for item in first_envelopes
            },
        )

        second = monitor.propose(
            rig["candidate"],
            second_envelopes,
            circuit_breaker=breaker1,
            now=NOW,
        )

        request2 = make_request(second)

        n = len(request1["target"])

        assert n >= 2

        assert request2["expected"] == (
            request1["target"]
        )

        assert first.proposal_hash != second.proposal_hash

        passed("SIGNED HISTORICAL AND FRESH REQUESTS PREPARED")

        for stage in (
            "after_sql_commit",
            "before_ack",
        ):

            label = stage.upper()

            path = tmp_path / (
                "m1-postcommit-crash-"
                + stage + ".sqlite3"
            )

            assert not path.exists()

            assert path.resolve().parent == (
                tmp_path.resolve()
            )

            store = SQLiteWitness(str(path))

            with closing(store.db):

                assert store.m1_compare_and_set_signed_registry(
                    None,
                    r1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert store.m1_compare_and_set_signed_circuit_breaker(
                    None,
                    b1,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert counts(store) == (0, 0, 0, 0)

                verify_integrity(store)

            passed(label + " CLEAN SIGNED BASELINE")

            recv, send = context.Pipe(duplex=False)

            process = context.Process(
                target=_m1_s2_postcommit_crash_worker,
                args=(
                    str(path),
                    request1,
                    NOW,
                    stage,
                    os.getpid(),
                    send,
                ),
                name="m1-test-postcommit-" + stage,
            )

            try:

                process.start()
                send.close()

                assert process.pid != os.getpid()

                assert recv.poll(timeout=25)

                report = recv.recv()

                assert report == {
                    "stage": stage,
                    "pid": process.pid,
                    "counts": (n, 1, 1, n),
                    "in_transaction": False,
                    "commit_count": 1,
                    "ack_delivered": False,
                }

                passed(label + " DURABLE COMMIT BEFORE CRASH")

                process.join(timeout=15)

                assert process.exitcode == 74

                assert not process.is_alive()

                # The worker must not have delivered a receipt.
                # Windows named pipes can report closure from poll()
                # as BrokenPipeError / WinError 109 instead of EOF.

                pipe_closed = False

                try:

                    if not recv.poll(timeout=5):

                        raise AssertionError(
                            "PIPE CLOSURE NOT OBSERVED"
                        )

                    unexpected_message = recv.recv()

                    raise AssertionError(
                        "UNEXPECTED MESSAGE AFTER CRASH: "
                        + repr(unexpected_message)
                    )

                except EOFError:

                    pipe_closed = True

                except BrokenPipeError as exc:

                    if getattr(exc, "winerror", None) != 109:

                        raise

                    pipe_closed = True

                assert pipe_closed

                passed(label + " ABRUPT EXIT AND LOST ACK VERIFIED")

            finally:

                try:

                    if process.pid is not None:

                        if process.is_alive():
                            process.terminate()
                            process.join(timeout=10)

                        if process.is_alive():
                            process.kill()
                            process.join(timeout=10)

                        assert not process.is_alive()

                    process.close()

                finally:

                    recv.close()
                    send.close()

            recovered = SQLiteWitness(str(path))

            with closing(recovered.db):

                assert counts(recovered) == (n, 1, 1, n)

                assert recovered.m1_read_checkpoints() == (
                    request1["target"]
                )

                assert recovered.m1_read_registry_state() == r1

                assert recovered.m1_read_circuit_breaker() == b1

                row = recovered.db.execute(
                    "SELECT receipt_json FROM "
                    "m1_evidence_commit_receipts "
                    "WHERE proposal_hash=?",
                    (first.proposal_hash,),
                ).fetchone()

                assert row is not None

                receipt = json.loads(row["receipt_json"])

                assert receipt["proposal_hash"] == (
                    first.proposal_hash
                )

                assert receipt["registry_revision"] == 1

                assert receipt["breaker_version"] == 1

                assert receipt["committed_at"] == NOW

                verify_integrity(recovered)

                passed(label + " FOUR COMPONENT STATE SURVIVED")

                evidence_state = snapshot(recovered)[0]

                recover_exact(
                    recovered, request1, receipt
                )

                passed(label + " ORIGINAL RECEIPT RECOVERED")

                assert recovered.m1_compare_and_set_signed_circuit_breaker(
                    b1,
                    b2,
                    signed_manifest=manifest1,
                    **root_config,
                ) is True

                assert recovered.m1_read_circuit_breaker() == b2

                assert recovered.m1_read_registry_state() == r1

                assert snapshot(recovered)[0] == evidence_state

                recover_exact(
                    recovered, request1, receipt
                )

                passed(label + " HISTORICAL RECOVERY WHILE OPEN")

                reject_stale(
                    recovered,
                    request2,
                    "breaker differs from current witness state",
                )

                passed(label + " FRESH CLOSED REQUEST REJECTED")

                assert recovered.m1_compare_and_set_signed_registry(
                    r1,
                    r2,
                    signed_manifest=manifest2,
                    **root_config,
                ) is True

                assert recovered.m1_read_registry_state() == r2

                assert recovered.m1_read_circuit_breaker() == b2

                assert snapshot(recovered)[0] == evidence_state

                recover_exact(
                    recovered, request1, receipt
                )

                reject_stale(
                    recovered,
                    request2,
                    "independent registry verification failed",
                )

                passed(label + " ROTATION RECOVERY AND STALE REJECTION")

                expired = max(
                    registry1.expires_at,
                    registry2.expires_at,
                    breaker1.expires_at,
                    breaker2.expires_at,
                ) + 1

                with patch("time.time", return_value=expired):

                    recover_exact(
                        recovered, request1, receipt
                    )

                    reject_stale(
                        recovered,
                        request2,
                        "independent registry verification failed",
                    )

                passed(label + " EXPIRED CONTROLS RECOVERY VERIFIED")

                assert counts(recovered) == (n, 1, 1, n)

                assert snapshot(recovered)[0] == evidence_state

                assert recovered.m1_read_registry_state() == r2

                assert recovered.m1_read_circuit_breaker() == b2

                verify_integrity(recovered)

                final_state = snapshot(recovered)

                passed(label + " NO DUPLICATES OR EXECUTION STATE")

            reopened = SQLiteWitness(str(path))

            with closing(reopened.db):

                assert snapshot(reopened) == final_state

                with patch("time.time", return_value=expired):

                    recover_exact(
                        reopened, request1, receipt
                    )

                    reject_stale(
                        reopened,
                        request2,
                        "independent registry verification failed",
                    )

                assert snapshot(reopened) == final_state

                verify_integrity(reopened)

            passed(label + " DURABLE REOPEN AND RECOVERY")

            path.unlink()

            assert not path.exists()

            for suffix in ("-wal", "-shm"):

                assert not Path(
                    str(path) + suffix
                ).exists()

            passed(label + " TEMPORARY DATABASE REMOVED")

        for proposal in (first, second):

            assert proposal.payload["proposal_state"] == (
                "proposed_only"
            )

            for field in (
                "authorization_grant",
                "reservation",
                "execution",
            ):

                assert proposal.payload[field] is None

        passed("PROPOSAL ONLY INVARIANTS PRESERVED")

    assert len(checks) == 26

    print(
        "PATCH 10E.17A POSTCOMMIT CRASH RECOVERY: "
        "26/26 PASS"
    )


def test_m1_s2_independent_policy_pinning():
    import hashlib
    import json
    from copy import deepcopy
    from dataclasses import asdict, FrozenInstanceError

    import pytest

    from services.settlement_intent_m1 import (
        M1Error,
        ServiceSettlementPolicy,
        verify_pinned_settlement_policy,
    )

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    def fingerprint(value):

        return hashlib.sha256(
            b"thronos/m1/settlement-policy/v1"
            + bytes([10])
            + canonical(value)
        ).hexdigest()

    pin = fingerprint(document)

    baseline = canonical(document)

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def verify(value, policy_pin=pin):

        return verify_pinned_settlement_policy(
            value,
            pinned_policy_fingerprint=policy_pin,
        )

    def reject(value, policy_pin, code):

        with pytest.raises(M1Error) as exc:

            verify(value, policy_pin)

        assert str(exc.value) == code

        assert canonical(document) == baseline

    def mutate(field, value):

        changed = deepcopy(document)
        changed[field] = value

        return changed

    # Valid baseline and canonical identity.

    policy = verify(document)

    assert isinstance(policy, ServiceSettlementPolicy)

    assert canonical(asdict(policy)) == baseline

    passed("VALID INDEPENDENT POLICY ACCEPTED")

    reordered = dict(
        reversed(list(document.items()))
    )

    assert verify(reordered) == policy

    assert fingerprint(reordered) == pin

    passed("JSON FIELD ORDER INDEPENDENCE")

    assert verify(deepcopy(document)) == policy

    passed("EXACT POLICY REPLAY ACCEPTED")

    assert type(policy.destination_script_allowlist) is tuple
    assert type(policy.change_script_allowlist) is tuple

    passed("IMMUTABLE ALLOWLIST TYPES")

    mutable = deepcopy(document)

    detached = verify(mutable)

    mutable["destination_script_allowlist"].append("55")
    mutable["max_payout_sats"] = 1

    assert detached == policy

    assert canonical(asdict(detached)) == baseline

    passed("CALLER MUTATION CANNOT ALTER POLICY")

    with pytest.raises(FrozenInstanceError):

        policy.max_fee_sats = 9999

    passed("FROZEN POLICY OBJECT ENFORCED")

    # Independent fingerprint requirements.

    with pytest.raises(TypeError):

        verify_pinned_settlement_policy(document)

    passed("MISSING PIN ARGUMENT REJECTED")

    invalid_pins = (
        None,
        "",
        123,
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "g" * 64,
        "sha256:" + pin,
    )

    for invalid_pin in invalid_pins:

        reject(
            document,
            invalid_pin,
            "POLICY_INDEPENDENT_PIN_INVALID",
        )

    passed("EIGHT MALFORMED PIN VECTORS REJECTED")

    wrong_pin = (
        ("0" if pin[0] != "0" else "1")
        + pin[1:]
    )

    reject(
        document,
        wrong_pin,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("INCORRECT VALID FORMAT PIN REJECTED")

    # Strict document shape.

    for value in (None, [], "policy", 123, True):

        reject(
            value,
            pin,
            "POLICY_DOCUMENT_INVALID",
        )

    passed("INVALID DOCUMENT TYPES REJECTED")

    for field in document:

        changed = deepcopy(document)

        del changed[field]

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_FIELDS_INVALID",
        )

    passed("ALL 17 MISSING FIELD VECTORS REJECTED")

    changed = mutate("unexpected_field", True)

    reject(
        changed,
        fingerprint(changed),
        "POLICY_DOCUMENT_FIELDS_INVALID",
    )

    passed("UNKNOWN EXTRA FIELD REJECTED")

    string_fields = (
        "policy_id",
        "version",
        "service_id",
        "network",
        "reserve_domain",
        "accounting_domain",
        "trusted_bootstrap_tip_hash",
    )

    for field in string_fields:

        changed = mutate(field, 123)

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_STRING_INVALID",
        )

    passed("ALL STRING FIELD TYPES ENFORCED")

    integer_fields = (
        "trusted_bootstrap_tip_height",
        "min_confirmations",
        "min_independent_sources",
        "max_evidence_age_seconds",
        "max_evidence_ttl_seconds",
        "max_payout_sats",
        "max_fee_sats",
        "min_reserve_after_sats",
    )

    for field in integer_fields:

        changed = mutate(field, True)

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_INTEGER_INVALID",
        )

    passed("ALL BOOLEAN INTEGER SUBSTITUTIONS REJECTED")

    for field in integer_fields:

        changed = mutate(field, 1.0)

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_INTEGER_INVALID",
        )

    passed("ALL FLOAT INTEGER SUBSTITUTIONS REJECTED")

    for field in integer_fields:

        changed = mutate(field, "10")

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_INTEGER_INVALID",
        )

    passed("ALL STRING INTEGER SUBSTITUTIONS REJECTED")

    for field in integer_fields:

        changed = mutate(field, -1)

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_INTEGER_INVALID",
        )

    passed("ALL NEGATIVE INTEGER VECTORS REJECTED")

    for invalid_id in (
        "",
        "x",
        "UPPERCASE",
        "invalid id",
        "x" * 97,
    ):

        changed = mutate("policy_id", invalid_id)

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_ID_INVALID",
        )

    passed("INVALID POLICY IDENTIFIERS REJECTED")

    changed = mutate("network", "mainnet")

    reject(
        changed,
        fingerprint(changed),
        "POLICY_DOCUMENT_NETWORK_INVALID",
    )

    passed("MAINNET POLICY REJECTED")

    for invalid_hash in (
        "",
        "a" * 63,
        "A" * 64,
        "z" * 64,
    ):

        changed = mutate(
            "trusted_bootstrap_tip_hash",
            invalid_hash,
        )

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_ANCHOR_INVALID",
        )

    passed("INVALID BOOTSTRAP HASHES REJECTED")

    # Strict allowlists.

    allowlists = (
        "destination_script_allowlist",
        "change_script_allowlist",
    )

    for field in allowlists:

        for value in ([], None, "51", 51, {}):

            changed = mutate(field, value)

            reject(
                changed,
                fingerprint(changed),
                "POLICY_DOCUMENT_ALLOWLIST_INVALID",
            )

    passed("EMPTY AND INVALID ALLOWLISTS REJECTED")

    for field in allowlists:

        changed = mutate(field, ["51", "51"])

        reject(
            changed,
            fingerprint(changed),
            "POLICY_DOCUMENT_ALLOWLIST_DUPLICATE",
        )

    passed("DUPLICATE SCRIPTS REJECTED")

    for field in allowlists:

        for script in (
            "",
            "5",
            "AA",
            "zz",
            "51 52",
            51,
            True,
            None,
            "51" * 10001,
        ):

            changed = mutate(field, [script])

            reject(
                changed,
                fingerprint(changed),
                "POLICY_DOCUMENT_SCRIPT_INVALID",
            )

    passed("INVALID SCRIPT ENCODINGS REJECTED")

    # Existing policy semantic validation.

    changed = mutate(
        "accounting_domain",
        document["reserve_domain"],
    )

    reject(
        changed,
        fingerprint(changed),
        "POLICY_DOMAIN_SEPARATION_INVALID",
    )

    passed("RESERVE AND ACCOUNTING ALIAS REJECTED")

    changed = mutate("min_confirmations", 0)

    reject(
        changed,
        fingerprint(changed),
        "POLICY_SOURCE_THRESHOLD_INVALID",
    )

    passed("ZERO CONFIRMATION POLICY REJECTED")

    changed = mutate("min_independent_sources", 1)

    reject(
        changed,
        fingerprint(changed),
        "POLICY_SOURCE_THRESHOLD_INVALID",
    )

    passed("SINGLE SOURCE POLICY REJECTED")

    for age in (0, 601):

        changed = mutate(
            "max_evidence_age_seconds", age
        )

        reject(
            changed,
            fingerprint(changed),
            "POLICY_EVIDENCE_AGE_INVALID",
        )

    passed("EVIDENCE AGE BOUNDARIES ENFORCED")

    for ttl in (0, 601):

        changed = mutate(
            "max_evidence_ttl_seconds", ttl
        )

        reject(
            changed,
            fingerprint(changed),
            "POLICY_EVIDENCE_TTL_INVALID",
        )

    passed("EVIDENCE TTL BOUNDARIES ENFORCED")

    # Valid modifications must never retain the original pin.

    mutations = (
        ("policy_id", "modified-policy"),
        ("version", "v2"),
        ("service_id", "modified-service"),
        ("reserve_domain", "modified-reserve"),
        ("accounting_domain", "modified-accounting"),
        ("destination_script_allowlist", ["51", "55"]),
        ("change_script_allowlist", ["53", "56"]),
        ("trusted_bootstrap_tip_height", 138),
        ("trusted_bootstrap_tip_hash", "b" * 64),
        ("min_confirmations", 5),
        ("min_independent_sources", 3),
        ("max_evidence_age_seconds", 61),
        ("max_evidence_ttl_seconds", 121),
        ("max_payout_sats", 1000001),
        ("max_fee_sats", 2001),
        ("min_reserve_after_sats", 9999),
    )

    for field, value in mutations:

        changed = mutate(field, value)

        assert fingerprint(changed) != pin

        reject(
            changed,
            pin,
            "POLICY_INDEPENDENT_PIN_MISMATCH",
        )

        # Prove the document is valid under a different
        # explicitly supplied synthetic pin. This is not
        # permission to replace a real provisioned pin.

        alternative = verify(
            changed,
            fingerprint(changed),
        )

        assert canonical(asdict(alternative)) == (
            canonical(changed)
        )

        passed(
            "ORIGINAL PIN REJECTS MODIFIED "
            + field.upper()
        )

    changed = mutate(
        "destination_script_allowlist",
        ["52", "51"],
    )

    reject(
        changed,
        pin,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("ALLOWLIST ORDER BOUND TO FINGERPRINT")

    changed = mutate(
        "max_payout_sats",
        document["max_payout_sats"] + 1,
    )

    attacker_digest = fingerprint(changed)

    assert attacker_digest != pin

    reject(
        changed,
        pin,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("RECOMPUTED REQUEST DIGEST CANNOT MATCH TRUSTED PIN")

    changed = mutate(
        "max_evidence_age_seconds",
        float("nan"),
    )

    with pytest.raises(M1Error) as exc:

        verify(changed)

    assert str(exc.value) == "CANONICAL_JSON_INVALID"

    passed("NONFINITE JSON VALUE REJECTED")

    assert canonical(document) == baseline

    assert verify(document) == policy

    assert fingerprint(document) == pin

    passed("ORIGINAL POLICY AND PIN PRESERVED")

    assert len(checks) == 48

    print(
        "PATCH 10F.2B INDEPENDENT POLICY PINNING: "
        "48/48 PASS"
    )


def test_m1_s2_independent_policy_provider():
    import hashlib
    import json
    from copy import deepcopy
    from dataclasses import asdict, FrozenInstanceError

    import pytest

    from services.settlement_intent_m1 import (
        M1Error,
        ServiceSettlementPolicy,
        PinnedSettlementPolicyProvider,
    )

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    def fingerprint(value):

        return hashlib.sha256(
            b"thronos/m1/settlement-policy/v1"
            + bytes([10])
            + canonical(value)
        ).hexdigest()

    baseline = canonical(document)

    pin = fingerprint(document)

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def provision(data, policy_pin=pin):

        return PinnedSettlementPolicyProvider(
            trusted_policy_json=data,
            independently_pinned_fingerprint=policy_pin,
        )

    provider = provision(baseline)

    identity = {
        "policy_id": document["policy_id"],
        "policy_version": document["version"],
        "policy_fingerprint": pin,
        "service_id": document["service_id"],
        "network": document["network"],
    }

    def verify_original():

        assert provider.fingerprint == pin

        assert provider.policy_identity() == identity

        assert canonical(
            provider.export_policy_document()
        ) == baseline

        resolved = provider.resolve(**identity)

        assert canonical(asdict(resolved)) == baseline

        assert canonical(document) == baseline

    def reject_provision(data, code, policy_pin=pin):

        with pytest.raises(M1Error) as exc:

            provision(data, policy_pin)

        assert str(exc.value) == code

        verify_original()

    def reject_request(changed, code):

        with pytest.raises(M1Error) as exc:

            provider.resolve(**changed)

        assert str(exc.value) == code

        verify_original()

    # 1. Valid provisioned configuration.

    policy = provider.resolve(**identity)

    assert isinstance(
        policy,
        ServiceSettlementPolicy,
    )

    verify_original()

    passed("VALID PROVISIONED POLICY ACCEPTED")

    # 2. Equivalent JSON formatting and field order.

    formatted = json.dumps(
        dict(reversed(list(document.items()))),
        indent=4,
    ).encode("utf-8")

    alternative = provision(formatted)

    assert alternative.fingerprint == pin

    assert alternative.resolve(**identity) == policy

    passed("CANONICAL JSON FORMATTING INDEPENDENCE")

    # 3. Export must not expose mutable internal state.

    exported = provider.export_policy_document()

    exported["max_payout_sats"] = 1

    exported["destination_script_allowlist"].append("55")

    verify_original()

    passed("EXPORTED DOCUMENT MUTATION ISOLATED")

    # 4. Identity export must also be detached.

    exported_identity = provider.policy_identity()

    exported_identity["policy_fingerprint"] = "0" * 64

    exported_identity["network"] = "mainnet"

    verify_original()

    passed("EXPORTED IDENTITY MUTATION ISOLATED")

    # 5. Frozen provider fields.

    for attribute, value in (
        ("_fingerprint", "0" * 64),
        ("_policy", None),
        ("_canonical_document", b"{}"),
    ):

        with pytest.raises(FrozenInstanceError):

            setattr(provider, attribute, value)

    verify_original()

    passed("PROVIDER ATTRIBUTE REPLACEMENT REJECTED")

    # 6. Frozen policy and immutable allowlists.

    assert type(policy.destination_script_allowlist) is tuple

    assert type(policy.change_script_allowlist) is tuple

    with pytest.raises(FrozenInstanceError):

        policy.max_fee_sats = 99999

    with pytest.raises(TypeError):

        policy.destination_script_allowlist[0] = "55"

    verify_original()

    passed("RESOLVED POLICY IMMUTABILITY VERIFIED")

    # 7. Only immutable bytes accepted for provisioning.

    for invalid in (
        None,
        baseline.decode("ascii"),
        bytearray(baseline),
        memoryview(baseline),
        document,
        123,
        True,
    ):

        reject_provision(
            invalid,
            "POLICY_PROVISIONING_BYTES_REQUIRED",
        )

    passed("NONBYTES PROVISIONING INPUT REJECTED")

    # 8. Document size boundaries.

    for invalid in (
        b"",
        b" " * 262145,
    ):

        reject_provision(
            invalid,
            "POLICY_PROVISIONING_SIZE_INVALID",
        )

    exact_limit = baseline + (
        b" " * (262144 - len(baseline))
    )

    assert provision(exact_limit).resolve(
        **identity
    ) == policy

    passed("PROVISIONING SIZE BOUNDARIES ENFORCED")

    # 9. Invalid UTF-8.

    for invalid in (
        bytes([255]),
        bytes([195, 40]),
    ):

        reject_provision(
            invalid,
            "POLICY_PROVISIONING_JSON_INVALID",
        )

    passed("INVALID UTF8 REJECTED")

    # 10. Malformed JSON.

    for invalid in (
        b"{",
        b'{"policy_id":}',
        baseline + b"{}",
        baseline + b" trailing",
    ):

        reject_provision(
            invalid,
            "POLICY_PROVISIONING_JSON_INVALID",
        )

    passed("MALFORMED JSON REJECTED")

    # 11. Duplicate top-level field.
    # Both values are identical: duplicate ambiguity
    # must still be rejected.

    duplicate = (
        b'{"policy_id":"synthetic-policy",'
        + baseline[1:]
    )

    reject_provision(
        duplicate,
        "POLICY_PROVISIONING_DUPLICATE_FIELD",
    )

    passed("DUPLICATE TOP LEVEL FIELD REJECTED")

    # 12. Duplicate nested field.

    reject_provision(
        b'{"nested":{"a":1,"a":2}}',
        "POLICY_PROVISIONING_DUPLICATE_FIELD",
    )

    passed("DUPLICATE NESTED FIELD REJECTED")

    # 13. Nonfinite JSON constants.

    for constant in (
        b"NaN",
        b"Infinity",
        b"-Infinity",
    ):

        reject_provision(
            b'{"value":' + constant + b"}",
            "POLICY_PROVISIONING_NONFINITE_VALUE",
        )

    passed("NONFINITE JSON CONSTANTS REJECTED")

    # 14. Top-level JSON object required.

    for invalid in (
        b"[]",
        b"null",
        b"true",
        b"123",
        b'"policy"',
    ):

        reject_provision(
            invalid,
            "POLICY_PROVISIONING_OBJECT_REQUIRED",
        )

    passed("NONOBJECT JSON DOCUMENTS REJECTED")

    # 15. Invalid independent pins.

    for invalid_pin in (
        None,
        "",
        123,
        "A" * 64,
        "g" * 64,
        "a" * 63,
        "a" * 65,
        "sha256:" + pin,
    ):

        reject_provision(
            baseline,
            "POLICY_INDEPENDENT_PIN_INVALID",
            invalid_pin,
        )

    passed("INVALID INDEPENDENT PINS REJECTED")

    # 16. Correct document with a different pin.

    wrong_pin = (
        ("0" if pin[0] != "0" else "1")
        + pin[1:]
    )

    reject_provision(
        baseline,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
        wrong_pin,
    )

    passed("INCORRECT INDEPENDENT PIN REJECTED")

    # 17. Changed document with original trusted pin.

    modified = deepcopy(document)

    modified["max_payout_sats"] += 1

    modified["min_confirmations"] = 1

    attacker_pin = fingerprint(modified)

    assert attacker_pin != pin

    reject_provision(
        canonical(modified),
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("MODIFIED POLICY WITH TRUSTED PIN REJECTED")

    # 18. Strict schema remains mandatory.

    incomplete = deepcopy(document)

    del incomplete["max_fee_sats"]

    reject_provision(
        canonical(incomplete),
        "POLICY_DOCUMENT_FIELDS_INVALID",
        fingerprint(incomplete),
    )

    extra = deepcopy(document)

    extra["override"] = True

    reject_provision(
        canonical(extra),
        "POLICY_DOCUMENT_FIELDS_INVALID",
        fingerprint(extra),
    )

    passed("STRICT POLICY SCHEMA PRESERVED")

    # 19. Exact request scope.

    for field, value in (
        ("policy_id", "other-policy"),
        ("policy_version", "v2"),
        ("service_id", "other-service"),
        ("network", "mainnet"),
    ):

        changed = dict(identity)

        changed[field] = value

        reject_request(
            changed,
            "POLICY_REQUEST_SCOPE_MISMATCH",
        )

    passed("ALL REQUEST SCOPE OVERRIDES REJECTED")

    # 20. A recomputed attacker fingerprint must not
    # replace the locally provisioned fingerprint.

    for invalid_pin in (
        wrong_pin,
        attacker_pin,
    ):

        changed = dict(identity)

        changed["policy_fingerprint"] = invalid_pin

        reject_request(
            changed,
            "POLICY_REQUEST_FINGERPRINT_MISMATCH",
        )

    passed("REQUEST FINGERPRINT OVERRIDE REJECTED")

    # 21. Strict request fingerprint encoding.

    for invalid_pin in (
        "",
        "A" * 64,
        "g" * 64,
        "a" * 63,
        "a" * 65,
        "sha256:" + pin,
    ):

        changed = dict(identity)

        changed["policy_fingerprint"] = invalid_pin

        reject_request(
            changed,
            "POLICY_REQUEST_FINGERPRINT_INVALID",
        )

    passed("MALFORMED REQUEST FINGERPRINTS REJECTED")

    # 22. Strict request identity field types.

    for field in identity:

        for invalid in (
            None,
            True,
            1,
            1.0,
            [],
            {},
        ):

            changed = dict(identity)

            changed[field] = invalid

            reject_request(
                changed,
                "POLICY_REQUEST_IDENTITY_INVALID",
            )

    passed("ALL REQUEST IDENTITY TYPES ENFORCED")

    # 23. Request processing must not expose a policy
    # or trusted-pin replacement argument.

    for field, value in (
        ("trusted_policy_json", canonical(modified)),
        ("independently_pinned_fingerprint", attacker_pin),
        ("policy", modified),
        ("policy_document", modified),
    ):

        changed = dict(identity)

        changed[field] = value

        with pytest.raises(TypeError):

            provider.resolve(**changed)

        verify_original()

    for field in identity:

        changed = dict(identity)

        del changed[field]

        with pytest.raises(TypeError):

            provider.resolve(**changed)

        verify_original()

    passed("REQUEST PROVISIONING OVERRIDES REJECTED")

    # 24. Original configuration remains exact.

    for _ in range(10):

        assert provider.resolve(**identity) is policy

        verify_original()

    assert fingerprint(document) == pin

    passed("ORIGINAL PROVISIONED POLICY PRESERVED")

    assert len(checks) == 24

    print(
        "PATCH 10F.3B INDEPENDENT POLICY PROVIDER: "
        "24/24 PASS"
    )


def test_m1_s2_local_policy_loader(tmp_path):
    import os
    import stat
    import json
    import hashlib

    from pathlib import Path
    from copy import deepcopy
    from types import SimpleNamespace
    from dataclasses import asdict
    from unittest.mock import patch

    import pytest

    from services.settlement_intent_m1 import (
        M1Error,
        PinnedSettlementPolicyProvider,
        load_local_pinned_settlement_policy,
    )

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    baseline = canonical(document)

    pin = hashlib.sha256(
        b"thronos/m1/settlement-policy/v1"
        + bytes([10])
        + baseline
    ).hexdigest()

    root = tmp_path.resolve()

    path = root / "approved-policy.json"

    path.write_bytes(baseline)

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def load(candidate=path, policy_pin=pin):

        return load_local_pinned_settlement_policy(
            candidate,
            independently_pinned_fingerprint=policy_pin,
        )

    def reject(candidate, code, policy_pin=pin):

        with pytest.raises(M1Error) as exc:

            load(candidate, policy_pin)

        assert str(exc.value) == code

    def verify_original():

        assert path.read_bytes() == baseline

        provider = load()

        assert provider.fingerprint == pin

        assert canonical(
            provider.export_policy_document()
        ) == baseline

    # 1. Real regular file.

    provider = load()

    assert isinstance(
        provider,
        PinnedSettlementPolicyProvider,
    )

    assert provider.fingerprint == pin

    assert canonical(
        provider.export_policy_document()
    ) == baseline

    passed("VALID LOCAL POLICY LOADED")

    # 2. Exact provisioned identity.

    policy = provider.resolve(
        **provider.policy_identity()
    )

    assert canonical(asdict(policy)) == baseline

    passed("EXACT POLICY IDENTITY PRESERVED")

    # 3. String and Path inputs.

    assert load(str(path)).resolve(
        **provider.policy_identity()
    ) == policy

    passed("ABSOLUTE STRING AND PATH INPUTS ACCEPTED")

    # 4. Alternative formatting.

    formatted = root / "formatted.json"

    formatted.write_bytes(
        json.dumps(
            document,
            indent=4,
        ).encode("utf-8")
    )

    assert load(formatted).resolve(
        **provider.policy_identity()
    ) == policy

    passed("CANONICAL FORMATTING INDEPENDENCE")

    # 5. Invalid pins must fail before filesystem access.

    with patch.object(
        Path,
        "lstat",
        side_effect=AssertionError(
            "UNEXPECTED FILESYSTEM INSPECTION"
        ),
    ), patch.object(
        os,
        "open",
        side_effect=AssertionError(
            "UNEXPECTED FILE OPEN"
        ),
    ):

        for invalid in (
            None,
            "",
            123,
            "A" * 64,
            "g" * 64,
            "a" * 63,
            "a" * 65,
        ):

            reject(
                path,
                "POLICY_INDEPENDENT_PIN_INVALID",
                invalid,
            )

    passed("INVALID PIN REJECTED BEFORE FILE ACCESS")

    # 6. Valid-format but incorrect pin.

    wrong_pin = (
        ("0" if pin[0] != "0" else "1")
        + pin[1:]
    )

    reject(
        path,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
        wrong_pin,
    )

    passed("INCORRECT INDEPENDENT PIN REJECTED")

    # 7. Modified policy.

    changed = deepcopy(document)

    changed["max_payout_sats"] += 1

    modified = root / "modified.json"

    modified.write_bytes(canonical(changed))

    reject(
        modified,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("MODIFIED POLICY CONTENT REJECTED")

    # 8. Invalid path types.

    for invalid in (
        None,
        123,
        True,
        [],
        {},
    ):

        reject(
            invalid,
            "POLICY_LOCAL_PATH_INVALID",
        )

    passed("INVALID PATH TYPES REJECTED")

    # 9. Relative paths.

    for invalid in (
        "policy.json",
        Path("policy.json"),
        "",
    ):

        reject(
            invalid,
            "POLICY_LOCAL_ABSOLUTE_PATH_REQUIRED",
        )

    passed("RELATIVE PATHS REJECTED")

    # 10. Explicit parent traversal.

    traversal = (
        root / ".." / "approved-policy.json"
    )

    reject(
        traversal,
        "POLICY_LOCAL_PATH_INVALID",
    )

    passed("PARENT TRAVERSAL REJECTED")

    # 11. Missing file.

    reject(
        root / "missing.json",
        "POLICY_LOCAL_FILE_UNAVAILABLE",
    )

    passed("MISSING FILE REJECTED")

    # 12. Directory instead of regular file.

    reject(
        root,
        "POLICY_LOCAL_REGULAR_FILE_REQUIRED",
    )

    passed("DIRECTORY INPUT REJECTED")

    # 13. Empty file.

    empty = root / "empty.json"

    empty.write_bytes(b"")

    reject(
        empty,
        "POLICY_LOCAL_SIZE_INVALID",
    )

    passed("EMPTY FILE REJECTED")

    # 14. Oversized file.

    oversized = root / "oversized.json"

    oversized.write_bytes(b" " * 262145)

    reject(
        oversized,
        "POLICY_LOCAL_SIZE_INVALID",
    )

    passed("OVERSIZED FILE REJECTED")

    # 15. Exact maximum file size.

    exact = root / "exact-limit.json"

    exact.write_bytes(
        baseline
        + b" " * (262144 - len(baseline))
    )

    assert exact.stat().st_size == 262144

    assert load(exact).resolve(
        **provider.policy_identity()
    ) == policy

    passed("EXACT 256 KIB LIMIT ACCEPTED")

    # 16. Malformed JSON.

    malformed = root / "malformed.json"

    malformed.write_bytes(b"{")

    reject(
        malformed,
        "POLICY_PROVISIONING_JSON_INVALID",
    )

    passed("MALFORMED POLICY JSON REJECTED")

    # 17. Duplicate fields.

    duplicate = root / "duplicate.json"

    duplicate.write_bytes(
        b'{"policy_id":"synthetic-policy",'
        + baseline[1:]
    )

    reject(
        duplicate,
        "POLICY_PROVISIONING_DUPLICATE_FIELD",
    )

    passed("DUPLICATE JSON FIELDS REJECTED")

    # 18. Invalid UTF-8.

    invalid_utf8 = root / "invalid-utf8.json"

    invalid_utf8.write_bytes(bytes([255]))

    reject(
        invalid_utf8,
        "POLICY_PROVISIONING_JSON_INVALID",
    )

    passed("INVALID UTF8 FILE REJECTED")

    real_lstat = Path.lstat
    real_fstat = os.fstat
    real_open = os.open
    real_read = os.read
    real_close = os.close

    def metadata(original, **changes):

        fields = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )

        values = {
            field: getattr(original, field)
            for field in fields
        }

        values["st_nlink"] = original.st_nlink

        values["st_file_attributes"] = getattr(
            original,
            "st_file_attributes",
            0,
        )

        values.update(changes)

        return SimpleNamespace(**values)

    # 19. Deterministic symbolic link metadata.
    # This simulation does not require Windows
    # Developer Mode or administrator privileges.

    def link_lstat(candidate):

        original = real_lstat(candidate)

        if candidate == path:

            return metadata(
                original,
                st_mode=stat.S_IFLNK | 0o777,
            )

        return original

    with patch.object(
        Path,
        "lstat",
        link_lstat,
    ), patch.object(
        os,
        "open",
        side_effect=AssertionError(
            "SYMLINK MUST NOT BE OPENED"
        ),
    ):

        reject(
            path,
            "POLICY_LOCAL_LINK_REJECTED",
        )

    passed("SYMLINK METADATA REJECTED")

    # 20. Simulated file reparse point.

    reparse_flag = getattr(
        stat,
        "FILE_ATTRIBUTE_REPARSE_POINT",
        0x400,
    )

    def reparse_lstat(candidate):

        original = real_lstat(candidate)

        if candidate == path:

            return metadata(
                original,
                st_file_attributes=reparse_flag,
            )

        return original

    with patch.object(
        Path,
        "lstat",
        reparse_lstat,
    ), patch.object(
        os,
        "open",
        side_effect=AssertionError(
            "REPARSE POINT MUST NOT BE OPENED"
        ),
    ):

        reject(
            path,
            "POLICY_LOCAL_REPARSE_POINT_REJECTED",
        )

    passed("FILE REPARSE POINT METADATA REJECTED")

    # 21. Simulated parent reparse point.

    def parent_reparse_lstat(candidate):

        original = real_lstat(candidate)

        if candidate == root:

            return metadata(
                original,
                st_file_attributes=reparse_flag,
            )

        return original

    with patch.object(
        Path,
        "lstat",
        parent_reparse_lstat,
    ), patch.object(
        os,
        "open",
        side_effect=AssertionError(
            "REPARSE PARENT MUST NOT BE TRAVERSED"
        ),
    ):

        reject(
            path,
            "POLICY_LOCAL_REPARSE_POINT_REJECTED",
        )

    passed("PARENT REPARSE POINT METADATA REJECTED")

    # Track actual file descriptors while performing
    # the remaining isolated fault-injection tests.

    opened = []
    closed = []

    def tracked_open(*args, **kwargs):

        fd = real_open(*args, **kwargs)

        opened.append(fd)

        return fd

    def tracked_close(fd):

        real_close(fd)

        closed.append(fd)

    def verify_cleanup():

        assert len(opened) == 1

        assert closed == opened

        opened.clear()
        closed.clear()

    # 22. File identity differs after opening.

    def substituted_fstat(fd):

        original = real_fstat(fd)

        return metadata(
            original,
            st_ino=original.st_ino + 1,
        )

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ), patch.object(
        os,
        "fstat",
        substituted_fstat,
    ):

        reject(
            path,
            "POLICY_LOCAL_FILE_CHANGED",
        )

    verify_cleanup()

    passed("OPENED FILE IDENTITY SUBSTITUTION REJECTED")

    # 23. Metadata changes after bounded read.

    calls = []

    def changed_fstat(fd):

        original = real_fstat(fd)

        calls.append(fd)

        if len(calls) == 2:

            return metadata(
                original,
                st_mtime_ns=original.st_mtime_ns + 1,
            )

        return original

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ), patch.object(
        os,
        "fstat",
        changed_fstat,
    ):

        reject(
            path,
            "POLICY_LOCAL_FILE_CHANGED",
        )

    assert len(calls) == 2

    verify_cleanup()

    passed("POSTREAD METADATA CHANGE REJECTED")

    # 24. Parent identity changes after reading.

    parent_calls = []

    def changed_parent_lstat(candidate):

        original = real_lstat(candidate)

        if candidate == root:

            parent_calls.append(candidate)

            if len(parent_calls) == 2:

                return metadata(
                    original,
                    st_ino=original.st_ino + 1,
                )

        return original

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ), patch.object(
        Path,
        "lstat",
        changed_parent_lstat,
    ):

        reject(
            path,
            "POLICY_LOCAL_FILE_CHANGED",
        )

    assert len(parent_calls) == 2

    verify_cleanup()

    passed("PARENT IDENTITY CHANGE REJECTED")

    # 25. File read failure and descriptor cleanup.

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ), patch.object(
        os,
        "read",
        side_effect=OSError(
            "SYNTHETIC READ FAILURE"
        ),
    ):

        reject(
            path,
            "POLICY_LOCAL_FILE_UNAVAILABLE",
        )

    verify_cleanup()

    passed("READ FAILURE CLOSES DESCRIPTOR")

    # 26. Successful load also closes the descriptor.

    read_sizes = []

    def tracked_read(fd, size):

        read_sizes.append(size)

        return real_read(fd, size)

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ), patch.object(
        os,
        "read",
        tracked_read,
    ):

        loaded = load(exact)

    verify_cleanup()

    assert read_sizes

    assert max(read_sizes) <= 65536

    assert loaded.fingerprint == pin

    passed("BOUNDED READ AND SUCCESSFUL CLEANUP VERIFIED")

    # 27. Parser rejection must not leak a descriptor.

    with patch.object(
        os,
        "open",
        tracked_open,
    ), patch.object(
        os,
        "close",
        tracked_close,
    ):

        reject(
            malformed,
            "POLICY_PROVISIONING_JSON_INVALID",
        )

    verify_cleanup()

    passed("PARSER FAILURE CLOSES DESCRIPTOR")

    # 28. Existing provisioned object remains detached
    # even if a temporary source file changes.

    detached_path = root / "detached.json"

    detached_path.write_bytes(baseline)

    detached_provider = load(detached_path)

    detached_path.write_bytes(canonical(changed))

    assert canonical(
        detached_provider.export_policy_document()
    ) == baseline

    reject(
        detached_path,
        "POLICY_INDEPENDENT_PIN_MISMATCH",
    )

    passed("PROVISIONED POLICY DETACHED FROM SOURCE FILE")

    # 29. Original policy and pin remain exact.

    verify_original()

    assert canonical(
        provider.export_policy_document()
    ) == baseline

    assert provider.fingerprint == pin

    assert provider.resolve(
        **provider.policy_identity()
    ) is policy

    passed("ORIGINAL POLICY AND PIN PRESERVED")

    assert len(checks) == 29

    print(
        "PATCH 10F.4C LOCAL POLICY LOADER: "
        "29/29 PASS"
    )

    print(
        "LINK AND REPARSE FAULTS: "
        "METADATA SIMULATION ONLY"
    )


def test_m1_s2_platform_specific_policy_metadata(tmp_path):
    import ast
    import os
    import stat
    import json
    import hashlib
    import inspect
    import textwrap

    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch

    import pytest

    from services.settlement_intent_m1 import (
        M1Error,
        load_local_pinned_settlement_policy,
    )

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    # Extract the exact production metadata helper.
    # Do not duplicate its implementation or modify os.name.

    source = textwrap.dedent(
        inspect.getsource(
            load_local_pinned_settlement_policy
        )
    )

    tree = ast.parse(source)

    loaders = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == (
            "load_local_pinned_settlement_policy"
        )
    ]

    assert len(loaders) == 1

    helpers = [
        node for node in loaders[0].body
        if isinstance(node, ast.FunctionDef)
        and node.name == "state"
    ]

    assert len(helpers) == 1

    helper_module = ast.Module(
        body=[helpers[0]],
        type_ignores=[],
    )

    compiled = compile(
        ast.fix_missing_locations(helper_module),
        "<isolated-production-metadata-helper>",
        "exec",
    )

    def platform_helper(platform):

        namespace = {
            "os": SimpleNamespace(
                name=platform
            ),
        }

        exec(compiled, namespace)

        return namespace["state"]

    windows_state = platform_helper("nt")

    posix_state = platform_helper("posix")

    original = {
        "st_dev": 100,
        "st_ino": 200,
        "st_mode": stat.S_IFREG | 0o600,
        "st_size": 580,
        "st_mtime_ns": 1797228307970758700,
        "st_ctime_ns": 1797228307955103900,
    }

    def metadata(**changes):

        return SimpleNamespace(
            **{**original, **changes}
        )

    baseline = metadata()

    # 1. Exact production helper extracted.

    assert callable(windows_state)
    assert callable(posix_state)

    passed("EXACT PRODUCTION STATE HELPER EXTRACTED")

    # 2. Windows stable baseline.

    assert windows_state(
        metadata()
    ) == windows_state(baseline)

    passed("WINDOWS STABLE METADATA ACCEPTED")

    # 3. POSIX stable baseline.

    assert posix_state(
        metadata()
    ) == posix_state(baseline)

    passed("POSIX STABLE METADATA ACCEPTED")

    # 4. Replay the exact timestamp discrepancy
    # captured during diagnostic 10F.4C-D5.

    captured_mismatch = metadata(
        st_ctime_ns=1797228307970758700
    )

    assert windows_state(
        captured_mismatch
    ) == windows_state(baseline)

    passed("WINDOWS D5 CTIME DISCREPANCY ACCEPTED")

    # 5. The same discrepancy remains detectable
    # under POSIX semantics.

    assert posix_state(
        captured_mismatch
    ) != posix_state(baseline)

    passed("POSIX CTIME DISCREPANCY DETECTED")

    # 6-10. Every common metadata invariant
    # must remain enforced on both platforms.

    for field in (
        "st_dev",
        "st_ino",
        "st_mode",
        "st_size",
        "st_mtime_ns",
    ):

        changed = metadata(
            **{field: original[field] + 1}
        )

        assert windows_state(
            changed
        ) != windows_state(baseline)

        assert posix_state(
            changed
        ) != posix_state(baseline)

        passed(
            field.upper()
            + " CHANGE DETECTED ON BOTH PLATFORMS"
        )

    # 11. No timestamp tolerance introduced.

    for delta in (
        -1000000000,
        -1,
        1,
        1000000000,
    ):

        changed = metadata(
            st_mtime_ns=(
                original["st_mtime_ns"] + delta
            )
        )

        assert windows_state(
            changed
        ) != windows_state(baseline)

        assert posix_state(
            changed
        ) != posix_state(baseline)

    passed("EXACT MTIME COMPARISON PRESERVED")

    # 12. A ctime difference must not conceal
    # any common metadata difference.

    for field in (
        "st_dev",
        "st_ino",
        "st_mode",
        "st_size",
        "st_mtime_ns",
    ):

        changed = metadata(
            **{
                field: original[field] + 1,
                "st_ctime_ns":
                    original["st_ctime_ns"] + 1,
            }
        )

        assert windows_state(
            changed
        ) != windows_state(baseline)

        assert posix_state(
            changed
        ) != posix_state(baseline)

    passed("CTIME DIFFERENCE CANNOT MASK OTHER CHANGES")

    # Real loader integration on the native platform.

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    data = canonical(document)

    pin = hashlib.sha256(
        b"thronos/m1/settlement-policy/v1"
        + bytes([10])
        + data
    ).hexdigest()

    path = (
        tmp_path.resolve()
        / "platform-policy.json"
    )

    path.write_bytes(data)

    def load():

        return load_local_pinned_settlement_policy(
            path,
            independently_pinned_fingerprint=pin,
        )

    def reject(expected):

        with pytest.raises(M1Error) as exc:

            load()

        assert str(exc.value) == expected

    provider = load()

    assert provider.fingerprint == pin

    real_open = os.open
    real_close = os.close
    real_fstat = os.fstat

    opened = []
    closed = []

    def tracked_open(*args, **kwargs):

        fd = real_open(*args, **kwargs)

        opened.append(fd)

        return fd

    def tracked_close(fd):

        real_close(fd)

        closed.append(fd)

    def check_cleanup():

        assert len(opened) == 1
        assert closed == opened

        opened.clear()
        closed.clear()

    def modified_fstat(fd, **changes):

        result = real_fstat(fd)

        values = {
            field: getattr(result, field)
            for field in original
        }

        values["st_nlink"] = result.st_nlink

        values["st_file_attributes"] = getattr(
            result,
            "st_file_attributes",
            0,
        )

        for field, delta in changes.items():

            values[field] += delta

        return SimpleNamespace(**values)

    # 13. Real loader with synthetic ctime-only
    # disagreement between lstat and fstat.

    def ctime_fstat(fd):

        return modified_fstat(
            fd,
            st_ctime_ns=15654800,
        )

    with patch.object(
        os, "open", tracked_open
    ), patch.object(
        os, "close", tracked_close
    ), patch.object(
        os, "fstat", ctime_fstat
    ):

        if os.name == "nt":

            loaded = load()

            assert loaded.fingerprint == pin

            assert (
                loaded.export_policy_document()
                == document
            )

        else:

            reject("POLICY_LOCAL_FILE_CHANGED")

    check_cleanup()

    passed("NATIVE LOADER CTIME BEHAVIOR VERIFIED")

    # 14. A ctime discrepancy combined with
    # a real metadata invariant mismatch
    # must still fail closed.

    def ctime_mtime_fstat(fd):

        return modified_fstat(
            fd,
            st_ctime_ns=15654800,
            st_mtime_ns=1,
        )

    with patch.object(
        os, "open", tracked_open
    ), patch.object(
        os, "close", tracked_close
    ), patch.object(
        os, "fstat", ctime_mtime_fstat
    ):

        reject("POLICY_LOCAL_FILE_CHANGED")

    check_cleanup()

    passed("NATIVE CTIME AND MTIME MISMATCH REJECTED")

    # 15. Pin verification remains mandatory
    # when Windows ctime disagreement is permitted.

    changed_document = dict(document)

    changed_document["max_payout_sats"] += 1

    path.write_bytes(
        canonical(changed_document)
    )

    if os.name == "nt":

        with patch.object(
            os, "open", tracked_open
        ), patch.object(
            os, "close", tracked_close
        ), patch.object(
            os, "fstat", ctime_fstat
        ):

            reject(
                "POLICY_INDEPENDENT_PIN_MISMATCH"
            )

        check_cleanup()

    else:

        reject(
            "POLICY_INDEPENDENT_PIN_MISMATCH"
        )

    passed("MODIFIED POLICY STILL REJECTED BY PIN")

    # 16. Original provisioned object unaffected.

    assert provider.fingerprint == pin

    assert (
        provider.export_policy_document()
        == document
    )

    assert canonical(
        provider.export_policy_document()
    ) == data

    path.write_bytes(data)

    assert load().fingerprint == pin

    passed("ORIGINAL PROVISIONED POLICY PRESERVED")

    assert len(checks) == 16

    print(
        "PATCH 10F.4E PLATFORM METADATA: "
        "16/16 PASS"
    )

    print("NATIVE PLATFORM:", os.name)

    print(
        "CROSS-PLATFORM HELPER CHECKS: "
        "ISOLATED SIMULATION"
    )


def test_m1_s2_policy_provider_reinitialization(tmp_path):
    import json
    import hashlib

    from copy import deepcopy
    from dataclasses import asdict
    from unittest.mock import patch

    import pytest

    from services import settlement_intent_m1 as service

    Provider = service.PinnedSettlementPolicyProvider
    M1Error = service.M1Error

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):

        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    def fingerprint(value):

        return hashlib.sha256(
            b"thronos/m1/settlement-policy/v1"
            + bytes([10])
            + canonical(value)
        ).hexdigest()

    baseline = canonical(document)
    pin = fingerprint(document)

    alternate = deepcopy(document)

    alternate["max_payout_sats"] += 1
    alternate["min_confirmations"] = 1

    alternate_bytes = canonical(alternate)
    alternate_pin = fingerprint(alternate)

    assert alternate_pin != pin

    checks = []

    def passed(label):

        checks.append(label)

        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def provision(data=baseline, policy_pin=pin):

        return Provider(
            trusted_policy_json=data,
            independently_pinned_fingerprint=policy_pin,
        )

    provider = provision()

    identity = provider.policy_identity()

    original_policy = provider.resolve(**identity)

    original_fields = {
        "_policy": provider._policy,
        "_fingerprint": provider._fingerprint,
        "_canonical_document": provider._canonical_document,
    }

    def verify_original():

        assert provider.fingerprint == pin

        assert provider.policy_identity() == identity

        assert canonical(
            provider.export_policy_document()
        ) == baseline

        assert provider.resolve(
            **identity
        ) is original_policy

        assert canonical(
            asdict(original_policy)
        ) == baseline

        for field, value in original_fields.items():

            assert getattr(provider, field) is value

    def reject_reinitialization(
        instance,
        data,
        policy_pin,
    ):

        with pytest.raises(M1Error) as exc:

            instance.__init__(
                trusted_policy_json=data,
                independently_pinned_fingerprint=policy_pin,
            )

        assert str(exc.value) == (
            "POLICY_PROVIDER_ALREADY_INITIALIZED"
        )

    # 1. Initial trusted provisioning.

    verify_original()

    passed("FIRST VALID INITIALIZATION ACCEPTED")

    # 2. Exact identical reinitialization.

    reject_reinitialization(
        provider,
        baseline,
        pin,
    )

    verify_original()

    passed("IDENTICAL REINITIALIZATION REJECTED")

    # 3. Equivalent document with different formatting.

    formatted = json.dumps(
        document,
        indent=4,
    ).encode("utf-8")

    assert formatted != baseline

    reject_reinitialization(
        provider,
        formatted,
        pin,
    )

    verify_original()

    passed("EQUIVALENT JSON REINITIALIZATION REJECTED")

    # 4. Modified document with the original pin.

    reject_reinitialization(
        provider,
        alternate_bytes,
        pin,
    )

    verify_original()

    passed("MODIFIED POLICY REINITIALIZATION REJECTED")

    # 5. Modified document and its own valid pin.

    reject_reinitialization(
        provider,
        alternate_bytes,
        alternate_pin,
    )

    verify_original()

    passed("VALID ALTERNATE POLICY AND PIN REJECTED")

    # 6. Original document with alternate pin.

    reject_reinitialization(
        provider,
        baseline,
        alternate_pin,
    )

    verify_original()

    passed("FINGERPRINT REPLACEMENT REJECTED")

    # 7. Guard takes precedence over JSON validation.

    for invalid in (
        b"{",
        b"",
        b" " * 262145,
        bytes([255]),
        None,
        123,
        {},
        bytearray(baseline),
    ):

        reject_reinitialization(
            provider,
            invalid,
            pin,
        )

        verify_original()

    passed("INVALID INPUT REJECTED BY INITIALIZATION GUARD")

    # 8. Guard takes precedence over pin validation.

    for invalid_pin in (
        None,
        "",
        123,
        "A" * 64,
        "g" * 64,
    ):

        reject_reinitialization(
            provider,
            baseline,
            invalid_pin,
        )

        verify_original()

    passed("INVALID REINITIALIZATION PINS REJECTED")

    # 9. Explicit class-level constructor invocation.

    with pytest.raises(M1Error) as exc:

        Provider.__init__(
            provider,
            trusted_policy_json=alternate_bytes,
            independently_pinned_fingerprint=alternate_pin,
        )

    assert str(exc.value) == (
        "POLICY_PROVIDER_ALREADY_INITIALIZED"
    )

    verify_original()

    passed("CLASS LEVEL CONSTRUCTOR REPLAY REJECTED")

    # 10. Guard must execute before JSON parsing
    # or independent policy verification.

    with patch.object(
        json,
        "loads",
        side_effect=AssertionError(
            "UNEXPECTED JSON PARSING"
        ),
    ), patch.object(
        service,
        "verify_pinned_settlement_policy",
        side_effect=AssertionError(
            "UNEXPECTED POLICY VERIFICATION"
        ),
    ):

        reject_reinitialization(
            provider,
            alternate_bytes,
            alternate_pin,
        )

    verify_original()

    passed("REINITIALIZATION REJECTED BEFORE PARSING")

    # 11-13. Each populated internal field is
    # sufficient to reject constructor replay.
    # These are deliberately synthetic objects.

    for field in (
        "_policy",
        "_fingerprint",
        "_canonical_document",
    ):

        partial = object.__new__(Provider)

        sentinel = object()

        object.__setattr__(
            partial,
            field,
            sentinel,
        )

        reject_reinitialization(
            partial,
            baseline,
            pin,
        )

        assert getattr(
            partial,
            field,
        ) is sentinel

        for other in original_fields:

            if other != field:

                assert not hasattr(partial, other)

        passed(
            "PARTIAL PROVIDER REJECTED: "
            + field
        )

    # 14. Even a populated field with None
    # must be treated as initialized.

    for field in original_fields:

        partial = object.__new__(Provider)

        object.__setattr__(
            partial,
            field,
            None,
        )

        reject_reinitialization(
            partial,
            baseline,
            pin,
        )

        assert hasattr(partial, field)

        assert getattr(
            partial,
            field,
        ) is None

    passed("NULL POPULATED FIELDS REJECT REINITIALIZATION")

    # 15. Failed initial provisioning must not
    # leave partially installed trusted fields.

    fresh = object.__new__(Provider)

    with pytest.raises(M1Error) as exc:

        fresh.__init__(
            trusted_policy_json=baseline,
            independently_pinned_fingerprint=alternate_pin,
        )

    assert str(exc.value) == (
        "POLICY_INDEPENDENT_PIN_MISMATCH"
    )

    for field in original_fields:

        assert not hasattr(fresh, field)

    passed("FAILED INITIAL PROVISIONING LEAVES NO POLICY STATE")

    # 16. A genuinely uninitialized object
    # may still undergo its first valid initialization.

    fresh.__init__(
        trusted_policy_json=baseline,
        independently_pinned_fingerprint=pin,
    )

    assert fresh.fingerprint == pin

    assert fresh.resolve(
        **identity
    ) == original_policy

    reject_reinitialization(
        fresh,
        alternate_bytes,
        alternate_pin,
    )

    passed("FIRST SUCCESSFUL INITIALIZATION REMAINS AVAILABLE")

    # 17. Separate provider instances remain independent.
    # This proves instance isolation, not authorization
    # to provision a new production policy.

    separate = provision(
        alternate_bytes,
        alternate_pin,
    )

    assert separate is not provider

    assert separate.fingerprint == alternate_pin

    assert separate.export_policy_document() == alternate

    assert separate.resolve(
        **separate.policy_identity()
    ).max_payout_sats == alternate["max_payout_sats"]

    verify_original()

    passed("SEPARATE PROVIDER INSTANCE ISOLATION VERIFIED")

    # 18. An alternate request cannot replace
    # the original provider's configured fingerprint.

    changed_identity = dict(identity)

    changed_identity["policy_fingerprint"] = alternate_pin

    with pytest.raises(M1Error) as exc:

        provider.resolve(**changed_identity)

    assert str(exc.value) == (
        "POLICY_REQUEST_FINGERPRINT_MISMATCH"
    )

    verify_original()

    passed("ALTERNATE REQUEST FINGERPRINT REJECTED")

    # 19. Repeated constructor calls preserve
    # exact original object references.

    for _ in range(20):

        reject_reinitialization(
            provider,
            alternate_bytes,
            alternate_pin,
        )

        verify_original()

    passed("REPEATED CONSTRUCTOR REPLAY PRESERVES ORIGINAL STATE")

    # 20. Local file loader remains compatible.

    path = (
        tmp_path.resolve()
        / "reinitialization-policy.json"
    )

    path.write_bytes(baseline)

    loaded = service.load_local_pinned_settlement_policy(
        path,
        independently_pinned_fingerprint=pin,
    )

    assert loaded.fingerprint == pin

    assert loaded.resolve(
        **identity
    ) == original_policy

    passed("LOCAL POLICY LOADER COMPATIBILITY VERIFIED")

    # 21. Loaded provider receives the same protection.

    loaded_policy = loaded.resolve(**identity)

    reject_reinitialization(
        loaded,
        alternate_bytes,
        alternate_pin,
    )

    assert loaded.resolve(
        **identity
    ) is loaded_policy

    assert loaded.fingerprint == pin

    assert loaded.export_policy_document() == document

    assert path.read_bytes() == baseline

    passed("FILE PROVISIONED PROVIDER REINITIALIZATION REJECTED")

    # 22. Final preservation of all original state.

    verify_original()

    assert fingerprint(document) == pin

    assert separate.fingerprint == alternate_pin

    assert loaded.fingerprint == pin

    passed("ALL ORIGINAL PROVISIONED STATE PRESERVED")

    assert len(checks) == 22

    print(
        "PATCH 10F.5B PROVIDER REINITIALIZATION: "
        "22/22 PASS"
    )

    print("SYNTHETIC POLICY DOCUMENTS ONLY")
    print("NO EXECUTION AUTHORITY")


def test_m1_s2_real_filesystem_policy_protection(tmp_path):
    import os
    import stat
    import json
    import hashlib
    import subprocess
    import tempfile

    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch

    import pytest

    from services.settlement_intent_m1 import (
        M1Error,
        load_local_pinned_settlement_policy,
    )

    document = {
        "policy_id": "synthetic-policy",
        "version": "v1",
        "service_id": "synthetic-service",
        "network": "regtest",
        "reserve_domain": "synthetic-reserve",
        "accounting_domain": "synthetic-accounting",
        "destination_script_allowlist": ["51", "52"],
        "change_script_allowlist": ["53", "54"],
        "trusted_bootstrap_tip_height": 137,
        "trusted_bootstrap_tip_hash": "a" * 64,
        "min_confirmations": 6,
        "min_independent_sources": 2,
        "max_evidence_age_seconds": 60,
        "max_evidence_ttl_seconds": 120,
        "max_payout_sats": 1000000,
        "max_fee_sats": 2000,
        "min_reserve_after_sats": 10000,
    }

    def canonical(value):
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

    data = canonical(document)

    pin = hashlib.sha256(
        b"thronos/m1/settlement-policy/v1"
        + bytes([10])
        + data
    ).hexdigest()

    checks = []

    def passed(label):
        checks.append(label)
        print(
            "PASS " + str(len(checks))
            + ": " + label
        )

    def load(path):
        return load_local_pinned_settlement_policy(
            path,
            independently_pinned_fingerprint=pin,
        )

    def reject(path, expected):
        with pytest.raises(M1Error) as exc:
            load(path)

        assert str(exc.value) == expected

    hardlink_error = (
        "POLICY_LOCAL_HARDLINK_REJECTED"
    )

    with tempfile.TemporaryDirectory(
        dir=str(tmp_path.resolve()),
        prefix="filesystem-security-",
    ) as temp:

        root = Path(temp).resolve()

        path = root / "approved-policy.json"

        path.write_bytes(data)

        provider = load(path)

        identity = provider.policy_identity()

        original_policy = provider.resolve(
            **identity
        )

        assert path.lstat().st_nlink == 1
        assert provider.fingerprint == pin

        passed("REAL SINGLE LINK POLICY ACCEPTED")

        alias = root / "hardlink-policy.json"

        os.link(path, alias)

        try:
            assert path.lstat().st_nlink == 2
            assert alias.lstat().st_nlink == 2
            assert os.path.samefile(path, alias)

            passed("REAL HARDLINK IDENTITY VERIFIED")

            with patch.object(
                os,
                "open",
                side_effect=AssertionError(
                    "HARDLINK MUST NOT OPEN"
                ),
            ):
                reject(alias, hardlink_error)

                passed(
                    "REAL HARDLINK ALIAS REJECTED BEFORE OPEN"
                )

                reject(path, hardlink_error)

                passed(
                    "ORIGINAL MULTIPLE LINK FILE REJECTED"
                )

        finally:
            alias.unlink()

        assert path.lstat().st_nlink == 1
        assert load(path).fingerprint == pin

        passed("SINGLE LINK RESTORED AND ACCEPTED")

        real_open = os.open
        real_close = os.close
        real_read = os.read
        real_fstat = os.fstat
        real_lstat = Path.lstat

        opened = []
        closed = []
        created = []

        def tracked_open(*args, **kwargs):
            fd = real_open(*args, **kwargs)
            opened.append(fd)
            return fd

        def tracked_close(fd):
            real_close(fd)
            closed.append(fd)

        def verify_cleanup(expected=1):
            assert len(opened) == expected
            assert closed == opened
            opened.clear()
            closed.clear()

        dynamic_alias = (
            root / "during-read-hardlink.json"
        )

        def linked_read(fd, size):
            chunk = real_read(fd, size)

            if chunk and not created:
                os.link(path, dynamic_alias)
                assert real_fstat(fd).st_nlink == 2
                created.append(True)

            return chunk

        try:
            with patch.object(
                os, "open", tracked_open
            ), patch.object(
                os, "close", tracked_close
            ), patch.object(
                os, "read", linked_read
            ):
                reject(path, hardlink_error)

            assert created == [True]

            assert dynamic_alias.exists()

            passed(
                "REAL HARDLINK CREATED DURING READ REJECTED"
            )

            verify_cleanup()

            passed(
                "DYNAMIC HARDLINK REJECTION CLOSES DESCRIPTOR"
            )

        finally:
            if dynamic_alias.exists():
                dynamic_alias.unlink()

        assert load(path).fingerprint == pin

        passed(
            "POLICY RECOVERS AFTER HARDLINK REMOVAL"
        )

        # Real symbolic links.

        file_link = root / "file-symlink.json"

        os.symlink(
            path,
            file_link,
            target_is_directory=False,
        )

        try:
            assert file_link.is_symlink()

            reject(
                file_link,
                "POLICY_LOCAL_LINK_REJECTED",
            )

            passed("REAL FILE SYMLINK REJECTED")

        finally:
            file_link.unlink()

        directory = root / "real-directory"
        directory.mkdir()

        nested = directory / "policy.json"
        nested.write_bytes(data)

        assert load(nested).fingerprint == pin

        directory_link = (
            root / "directory-symlink"
        )

        os.symlink(
            directory,
            directory_link,
            target_is_directory=True,
        )

        try:
            assert directory_link.is_symlink()

            reject(
                directory_link / "policy.json",
                "POLICY_LOCAL_LINK_REJECTED",
            )

            passed(
                "REAL DIRECTORY SYMLINK REJECTED"
            )

        finally:
            if os.name == "nt":
                os.rmdir(directory_link)
            else:
                directory_link.unlink()

        # Native Windows junction acceptance.
        # No junction simulation is counted as a pass.

        if os.name == "nt":
            junction = root / "junction-directory"

            cmd = (
                Path(os.environ["SystemRoot"])
                / "System32"
                / "cmd.exe"
            )

            result = subprocess.run(
                [
                    str(cmd),
                    "/d",
                    "/c",
                    "mklink",
                    "/J",
                    junction.name,
                    directory.name,
                ],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=15,
            )

            try:
                assert result.returncode == 0, (
                    result.stdout,
                    result.stderr,
                )

                assert junction.is_junction()

                assert (
                    junction.lstat().st_file_attributes
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                )

                assert os.path.samefile(
                    junction,
                    directory,
                )

                passed(
                    "REAL WINDOWS JUNCTION VERIFIED"
                )

                reject(
                    junction / "policy.json",
                    "POLICY_LOCAL_REPARSE_POINT_REJECTED",
                )

                passed(
                    "REAL WINDOWS JUNCTION REJECTED"
                )

            finally:
                if junction.is_junction():
                    os.rmdir(junction)

        else:
            print(
                "WINDOWS JUNCTION CHECKS: "
                "NOT APPLICABLE ON POSIX"
            )

        # Deterministic link-count fault injection.
        # All other metadata fields remain unchanged.

        missing = object()

        def metadata(original, links):
            fields = (
                "st_dev",
                "st_ino",
                "st_mode",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
            )

            values = {
                field: getattr(original, field)
                for field in fields
            }

            values["st_file_attributes"] = getattr(
                original,
                "st_file_attributes",
                0,
            )

            if links is not missing:
                values["st_nlink"] = links

            return SimpleNamespace(**values)

        def stage_fault(stage, links):
            path_calls = []
            fd_calls = []
            read_calls = []

            def fault_lstat(candidate):
                result = real_lstat(candidate)

                if candidate == path:
                    path_calls.append(candidate)

                    if (
                        stage == "initial"
                        and len(path_calls) == 1
                    ) or (
                        stage == "final"
                        and len(path_calls) == 2
                    ):
                        return metadata(
                            result,
                            links,
                        )

                return result

            def fault_fstat(fd):
                result = real_fstat(fd)

                fd_calls.append(fd)

                if (
                    stage == "opened"
                    and len(fd_calls) == 1
                ) or (
                    stage == "postread"
                    and len(fd_calls) == 2
                ):
                    return metadata(
                        result,
                        links,
                    )

                return result

            def tracked_read(fd, size):
                read_calls.append(size)
                return real_read(fd, size)

            with patch.object(
                Path, "lstat", fault_lstat
            ), patch.object(
                os, "fstat", fault_fstat
            ), patch.object(
                os, "open", tracked_open
            ), patch.object(
                os, "close", tracked_close
            ), patch.object(
                os, "read", tracked_read
            ):
                reject(path, hardlink_error)

            expected_calls = {
                "initial": (1, 0, False, 0),
                "opened": (1, 1, False, 1),
                "postread": (1, 2, True, 1),
                "final": (2, 2, True, 1),
            }

            path_count, fd_count, read_seen, open_count = (
                expected_calls[stage]
            )

            assert len(path_calls) == path_count
            assert len(fd_calls) == fd_count
            assert bool(read_calls) == read_seen

            verify_cleanup(open_count)

            assert path.lstat().st_nlink == 1

        stages = (
            "initial",
            "opened",
            "postread",
            "final",
        )

        # Four independently exercised guards.

        for stage in stages:
            stage_fault(stage, 2)

            passed(
                stage.upper()
                + " MULTIPLE LINK COUNT REJECTED"
            )

        # Missing metadata at every stage.

        for stage in stages:
            stage_fault(stage, missing)

        passed(
            "MISSING LINK COUNT REJECTED AT ALL FOUR STAGES"
        )

        # Strict type and value validation.

        invalid_counts = (
            0,
            -1,
            3,
            1.0,
            "1",
            True,
            False,
            None,
        )

        for links in invalid_counts:
            for stage in stages:
                stage_fault(stage, links)

        passed(
            "INVALID LINK COUNTS REJECTED AT ALL FOUR STAGES"
        )

        # Ensure link-count validation cannot
        # bypass cryptographic policy pinning.

        changed = dict(document)
        changed["max_payout_sats"] += 1

        modified = root / "modified-policy.json"

        modified.write_bytes(
            canonical(changed)
        )

        assert modified.lstat().st_nlink == 1

        reject(
            modified,
            "POLICY_INDEPENDENT_PIN_MISMATCH",
        )

        passed(
            "SINGLE LINK MODIFIED POLICY REJECTED BY PIN"
        )

        assert nested.read_bytes() == data

        assert load(nested).fingerprint == pin

        passed("REAL DIRECTORY TARGET PRESERVED")

        assert path.read_bytes() == data
        assert path.lstat().st_nlink == 1

        assert provider.fingerprint == pin
        assert provider.policy_identity() == identity

        assert provider.resolve(
            **identity
        ) is original_policy

        assert (
            provider.export_policy_document()
            == document
        )

        assert load(path).fingerprint == pin

        passed(
            "ORIGINAL POLICY AND PROVIDER PRESERVED"
        )

    assert not root.exists()

    passed("TEMPORARY FILESYSTEM CLEANUP VERIFIED")

    expected = 22 if os.name == "nt" else 20

    assert len(checks) == expected

    print(
        "PATCH 10F.6D FILESYSTEM SECURITY: "
        + str(len(checks))
        + "/"
        + str(expected)
        + " PASS"
    )

    print("REAL FILESYSTEM LINK TESTS EXECUTED")
    print("FOUR STAGE LINK COUNT VALIDATION VERIFIED")
    print("SYNTHETIC METADATA FAULTS EXPLICITLY TESTED")
    print("NO ACL MODIFICATION")
    print("NO EXECUTION AUTHORITY")
