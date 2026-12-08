from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from thronos_regtest_settlement import recovery
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.registry import (
    assert_registry_role_pins, import_public_registry_zip, key_fingerprint,
    load_current_pinned_registry, load_historical_pinned_registry,
)
from thronos_regtest_settlement.rotation import create_quiescence_attestation
from thronos_regtest_settlement.protocol import verify_bundle
from test_regtest_settlement_v0548 import make_bundle
from thronos_regtest_settlement.security import ContractError, b64u, public_key_bytes
from thronos_regtest_settlement.witness import SQLiteWitness, build_genesis

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_DIR = ROOT / "config" / "regtest-v0550"
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


class EmptyWitness:
    def read(self):
        raise ContractError("WITNESS_NOT_INITIALIZED", "empty test witness")


def _record(role: str, private: Ed25519PrivateKey, key_id: str, identity: str) -> dict:
    public = b64u(public_key_bytes(private.public_key()))
    return {"role": role, "key_id": key_id, "identity": identity, "algorithm": "Ed25519",
            "network": "regtest", "public_key": public, "fingerprint": key_fingerprint(public),
            "not_before": "2026-01-01T00:00:00Z", "not_after": "2028-01-01T00:00:00Z", "status": "active"}


def _synthetic_registries():
    old_authority, old_operator, receipt = (Ed25519PrivateKey.generate() for _ in range(3))
    authority, operator, anchor = (Ed25519PrivateKey.generate() for _ in range(3))
    old = {"profile": "thronos-regtest-public-key-registry-v0.5.4.8", "network": "regtest", "schema_version": 1,
           "keys": [_record("authority", old_authority, "old-a", "Old Authority"),
                    _record("operator", old_operator, "old-o", "Old Operator"),
                    _record("receipt", receipt, "receipt", "Receipt")]}
    target = {"profile": "thronos-regtest-public-key-registry-v0.5.5.0", "network": "regtest", "schema_version": 1,
              "keys": [_record("authority", authority, "new-a", "New Authority"),
                       _record("operator", operator, "new-o", "New Operator"),
                       _record("receipt", receipt, "receipt", "Receipt")]}
    anchor_record = _record("independent_recovery", anchor, "recovery-root-1", "Offline Recovery Trustee")
    return old, target, old_authority, old_operator, receipt, authority, operator, anchor, anchor_record


def _quiescent(tmp_path: Path):
    old, target, old_authority, old_operator, receipt, authority, operator, anchor, anchor_record = _synthetic_registries()
    witness = SQLiteWitness(tmp_path / "witness.sqlite3", genesis=build_genesis("thronos-earn-regtest-v0548"), initialize=True)
    journal = DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
                             authority_id="thronos-earn-regtest-v0548", epoch=1, bootstrap=True)
    checkpoint = journal.assert_synchronized()
    quiescence = create_quiescence_attestation(journal, old, receipt, rotation_id="recovery-test-1", now=NOW)
    checkpoint = journal.assert_synchronized()
    journal.close()
    witness.db.close()
    return (old, target, authority, operator, anchor, anchor_record, checkpoint, quiescence)


def _pin_test_roles(monkeypatch, old, target):
    monkeypatch.setattr(recovery, "assert_registry_role_pins", lambda *_args, **_kwargs: None)
    target_by_role = {row["role"]: row for row in target["keys"]}
    monkeypatch.setattr(recovery, "V0549_AUTHORITY_FINGERPRINT", target_by_role["authority"]["fingerprint"])
    monkeypatch.setattr(recovery, "V0550_OPERATOR_FINGERPRINT", target_by_role["operator"]["fingerprint"])
    monkeypatch.setattr(recovery, "V0550_RECEIPT_FINGERPRINT", target_by_role["receipt"]["fingerprint"])


def test_v0550_archive_manifest_and_all_pinned_role_fingerprints():
    registry = import_public_registry_zip(REGISTRY_DIR / "registry-v0550.zip", release="v0550")
    loaded = load_current_pinned_registry(REGISTRY_DIR / "trusted-regtest-registry.json", REGISTRY_DIR / "trusted-regtest-registry.pin.json")
    assert loaded == registry
    roles = {row["role"]: row for row in loaded["keys"]}
    assert roles["authority"]["fingerprint"] == "sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec"
    assert roles["operator"]["key_id"] == "thronos-regtest-operator-v0550"
    assert roles["operator"]["fingerprint"] == "sha256:a8b2b21997a085b4149d17db8f467a9eee9c45eb7d0f1a98c04119afcae6478a"
    assert roles["receipt"]["fingerprint"] == "sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6"
    prior = load_historical_pinned_registry(ROOT / "config/regtest-v0549/trusted-regtest-registry.json", ROOT / "config/regtest-v0549/trusted-regtest-registry.pin.json")
    prior_roles = {row["role"]: row for row in prior["keys"]}
    for role in ("authority", "receipt"):
        assert roles[role]["key_id"] == prior_roles[role]["key_id"]
        assert roles[role]["public_key"] == prior_roles[role]["public_key"]
        assert roles[role]["not_after"] == prior_roles[role]["not_after"]
    assert load_historical_pinned_registry(ROOT / "config/regtest-v0549/trusted-regtest-registry.json", ROOT / "config/regtest-v0549/trusted-regtest-registry.pin.json")["keys"]


def test_registry_rejects_operator_fingerprint_replacement_and_v0549_downgrade():
    registry = json.loads((REGISTRY_DIR / "trusted-regtest-registry.json").read_text())
    operator = next(row for row in registry["keys"] if row["role"] == "operator")
    operator["fingerprint"] = "sha256:" + "0" * 64
    with pytest.raises(ContractError, match="fingerprint"):
        assert_registry_role_pins(registry, "v0550")
    registry["keys"][1]["status"] = "revoked"
    with pytest.raises(ContractError, match="active"):
        assert_registry_role_pins(registry, "v0550")
    with pytest.raises(ContractError, match="current"):
        load_current_pinned_registry(ROOT / "config/regtest-v0549/trusted-regtest-registry.json", ROOT / "config/regtest-v0549/trusted-regtest-registry.pin.json")



def test_retired_v0547_grant_cannot_execute_under_v0550_registry():
    old_authority, old_operator, receipt = (Ed25519PrivateKey.generate() for _ in range(3))
    old = {"profile": "thronos-regtest-public-key-registry-v0.5.4.8", "network": "regtest", "schema_version": 1,
           "keys": [_record("authority", old_authority, "old-a", "Old Authority"),
                    _record("operator", old_operator, "old-o", "Old Operator"),
                    _record("receipt", receipt, "receipt", "Receipt")]}
    keys = {"authority": old_authority, "operator": old_operator, "receipt": receipt}
    _, _, grant, _, _ = make_bundle(old, keys, now=NOW)
    current = load_current_pinned_registry(REGISTRY_DIR / "trusted-regtest-registry.json",
                                           REGISTRY_DIR / "trusted-regtest-registry.pin.json")
    with pytest.raises(ContractError):
        verify_bundle(grant, current, now=NOW)

def test_never_initialized_requires_absent_local_evidence_and_uninitialized_independent_witness(tmp_path):
    result = recovery.inspect_recovery_state(tmp_path / "journal.sqlite3", tmp_path / "signed", EmptyWitness())
    assert result["state"] == "verified_never_initialized"
    assert result["recovery_allowed"] is False
    assert result["candidate_for_fresh_genesis"] is True
    (tmp_path / "journal.sqlite3.anchor.json").write_text("{}")
    result = recovery.inspect_recovery_state(tmp_path / "journal.sqlite3", tmp_path / "signed", EmptyWitness())
    assert result["state"] == "unsafe_or_unknown"
    assert result["recovery_allowed"] is False


def test_initialized_state_requires_exact_journal_anchor_and_independent_witness(tmp_path):
    genesis = build_genesis("thronos-earn-regtest-v0548")
    witness = SQLiteWitness(tmp_path / "witness.sqlite3", genesis=genesis, initialize=True)
    journal = DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
                             authority_id="thronos-earn-regtest-v0548", epoch=1, bootstrap=True)
    checkpoint = journal.assert_synchronized()
    journal.close()
    result = recovery.inspect_recovery_state(tmp_path / "journal.sqlite3", tmp_path / "signed", witness)
    assert result["state"] == "initialized_synchronized"
    assert result["ready_for_authorized_recovery"] is False
    class Divergent:
        def read(self): return {**checkpoint, "sequence": 5}
    assert recovery.inspect_recovery_state(tmp_path / "journal.sqlite3", tmp_path / "signed", Divergent())["state"] == "unsafe_or_unknown"
    witness.db.close()


def test_initialized_recovery_verifies_independent_anchor_and_new_role_acknowledgments(tmp_path, monkeypatch):
    old, target, authority, operator, anchor, anchor_record, checkpoint, quiescence = _quiescent(tmp_path)
    _pin_test_roles(monkeypatch, old, target)
    certificate = recovery.create_recovery_authorization(
        old, target, checkpoint, quiescence, authority, operator, anchor, anchor_record,
        recovery_id="recovery-test-1", now=NOW, expires_at=NOW + timedelta(hours=2))
    monkeypatch.setattr(recovery, "PINNED_RECOVERY_ANCHOR_FINGERPRINT", anchor_record["fingerprint"])
    verified = recovery.verify_recovery_authorization(certificate, old, target, checkpoint, anchor_record,
                                                       anchor_record["fingerprint"], now=NOW + timedelta(minutes=5))
    assert verified["verified"] is True
    assert verified["executable"] is False
    assert verified["target_checkpoint"]["epoch"] == 2
    assert verified["target_checkpoint"]["previous_checkpoint_hash"] == checkpoint["checkpoint_hash"]
    assert verified["target_checkpoint"]["event_id"] == "authority-operator-recovery:recovery-test-1"


def test_two_new_role_signatures_do_not_substitute_for_independent_recovery_anchor(tmp_path, monkeypatch):
    old, target, authority, operator, anchor, anchor_record, checkpoint, quiescence = _quiescent(tmp_path)
    _pin_test_roles(monkeypatch, old, target)
    certificate = recovery.create_recovery_authorization(
        old, target, checkpoint, quiescence, authority, operator, anchor, anchor_record,
        recovery_id="recovery-test-1", now=NOW, expires_at=NOW + timedelta(hours=1))
    monkeypatch.setattr(recovery, "PINNED_RECOVERY_ANCHOR_FINGERPRINT", anchor_record["fingerprint"])
    with pytest.raises(ContractError, match="independently administered"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, None, None, now=NOW)
    certificate.pop("recovery_anchor_signature")
    with pytest.raises(ContractError, match="unrecognized fields"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, anchor_record,
                                              anchor_record["fingerprint"], now=NOW)


def test_recovery_rejects_replay_conflict_expiry_and_anchor_substitution(tmp_path, monkeypatch):
    old, target, authority, operator, anchor, anchor_record, checkpoint, quiescence = _quiescent(tmp_path)
    _pin_test_roles(monkeypatch, old, target)
    certificate = recovery.create_recovery_authorization(
        old, target, checkpoint, quiescence, authority, operator, anchor, anchor_record,
        recovery_id="recovery-test-1", now=NOW, expires_at=NOW + timedelta(hours=1))
    monkeypatch.setattr(recovery, "PINNED_RECOVERY_ANCHOR_FINGERPRINT", anchor_record["fingerprint"])
    with pytest.raises(ContractError, match="expired"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, anchor_record,
                                              anchor_record["fingerprint"], now=NOW + timedelta(hours=1))
    changed = {**checkpoint, "sequence": checkpoint["sequence"] + 1}
    with pytest.raises(ContractError, match="exact current"):
        recovery.verify_recovery_authorization(certificate, old, target, changed, anchor_record,
                                              anchor_record["fingerprint"], now=NOW)
    other = _record("independent_recovery", Ed25519PrivateKey.generate(), "recovery-root-2", "Other Trustee")
    with pytest.raises(ContractError, match="package pin"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, other,
                                              other["fingerprint"], now=NOW)
    revoked_anchor = {**anchor_record, "status": "revoked"}
    with pytest.raises(ContractError, match="separately pinned"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, revoked_anchor,
                                              anchor_record["fingerprint"], now=NOW)
    committed = recovery.recovery_target_checkpoint(checkpoint, certificate["recovery_id"], certificate["authorization_hash"])
    with pytest.raises(ContractError, match="exact current"):
        recovery.verify_recovery_authorization(certificate, old, target, committed, anchor_record,
                                              anchor_record["fingerprint"], now=NOW)


def test_untrusted_caller_cannot_self_pin_recovery_anchor(tmp_path, monkeypatch):
    old, target, authority, operator, anchor, anchor_record, checkpoint, quiescence = _quiescent(tmp_path)
    _pin_test_roles(monkeypatch, old, target)
    certificate = recovery.create_recovery_authorization(
        old, target, checkpoint, quiescence, authority, operator, anchor, anchor_record,
        recovery_id="recovery-test-1", now=NOW, expires_at=NOW + timedelta(hours=1))
    assert recovery.PINNED_RECOVERY_ANCHOR_FINGERPRINT is None
    with pytest.raises(ContractError, match="independent recovery fingerprint is pinned"):
        recovery.verify_recovery_authorization(certificate, old, target, checkpoint, anchor_record,
                                              anchor_record["fingerprint"], now=NOW)
