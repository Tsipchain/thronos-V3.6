from __future__ import annotations

import copy
import hashlib
import json
import threading
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jsonschema import validate

from thronos_regtest_settlement import registry as registry_module
from thronos_regtest_settlement import rotation as rotation_module
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.protocol import make_receipt, make_settlement_event, verify_bundle, verify_settlement_event
from thronos_regtest_settlement.registry import (
    ROLE_IDENTITIES, ROLE_IDENTITIES_V0549, assert_private_matches, import_public_registry_zip,
    key_fingerprint, load_current_pinned_registry, load_historical_pinned_registry, load_pinned_registry,
)
from thronos_regtest_settlement.rotation import (
    create_migration_attestation, create_quiescence_attestation, create_rotation_certificate,
    registry_sha256, rotation_checkpoint, verify_migration_attestation,
    verify_retired_evidence_for_audit, verify_rotation_certificate,
)
from thronos_regtest_settlement.security import ContractError, b64u, iso, public_key_bytes, utc_now
from thronos_regtest_settlement.witness import SQLiteWitness, build_genesis

from test_regtest_settlement_v0548 import build_witness_tx, make_bundle


REPO = Path(__file__).resolve().parents[1]
OLD_REGISTRY_PATH = REPO / "config/regtest-v0547/trusted-regtest-registry.json"
OLD_PIN_PATH = REPO / "config/regtest-v0547/trusted-regtest-registry.pin.json"
NEW_REGISTRY_PATH = REPO / "config/regtest-v0549/trusted-regtest-registry.json"
NEW_PIN_PATH = REPO / "config/regtest-v0549/trusted-regtest-registry.pin.json"
ARCHIVE_PATH = REPO / "config/regtest-v0549/registry-v0549.zip"
AUTHORITY_FP = "sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec"
OPERATOR_FP = "sha256:0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941"
RECEIPT_FP = "sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6"


@contextmanager
def _raises_code(code: str):
    with pytest.raises(ContractError) as raised:
        yield
    assert raised.value.code == code


def _row(role: str, key: Ed25519PrivateKey, release: str) -> dict:
    key_id, identity = (ROLE_IDENTITIES if release == "v0547" else ROLE_IDENTITIES_V0549)[role]
    public = b64u(public_key_bytes(key.public_key()))
    return {"role": role, "key_id": key_id, "identity": identity, "algorithm": "Ed25519", "network": "regtest",
            "public_key": public, "fingerprint": key_fingerprint(public), "not_before": "2026-01-01T00:00:00Z",
            "not_after": "2028-01-01T00:00:00Z", "status": "active"}


def _synthetic_pair(monkeypatch):
    old_keys = {role: Ed25519PrivateKey.generate() for role in ("authority", "operator", "receipt")}
    new_authority = Ed25519PrivateKey.generate()
    old = {"profile": "thronos-regtest-public-key-registry-v0.5.4.8", "schema_version": 1,
           "network": "regtest", "source_manifest_sha256": "sha256:" + "a" * 64,
           "source_archive_sha256": "sha256:" + "b" * 64,
           "keys": [_row(role, old_keys[role], "v0547") for role in ("authority", "operator", "receipt")]}
    new_keys = {**old_keys, "authority": new_authority}
    new = {"profile": "thronos-regtest-public-key-registry-v0.5.4.9", "schema_version": 1,
           "network": "regtest", "source_manifest_sha256": "sha256:" + "c" * 64,
           "source_archive_sha256": "sha256:" + "d" * 64,
           "keys": [_row(role, new_keys[role], "v0549") for role in ("authority", "operator", "receipt")]}
    preserved = {role: next(row["fingerprint"] for row in old["keys"] if row["role"] == role) for role in ("operator", "receipt")}
    old_hash, new_hash = registry_sha256(old), registry_sha256(new)
    new_authority_fp = next(row["fingerprint"] for row in new["keys"] if row["role"] == "authority")
    monkeypatch.setattr(registry_module, "PINNED_REGISTRY_SHA256", old_hash)
    monkeypatch.setattr(rotation_module, "PINNED_REGISTRY_SHA256", old_hash)
    monkeypatch.setattr(registry_module, "PINNED_V0549_REGISTRY_SHA256", new_hash)
    monkeypatch.setattr(rotation_module, "PINNED_V0549_REGISTRY_SHA256", new_hash)
    monkeypatch.setattr(registry_module, "V0549_AUTHORITY_FINGERPRINT", new_authority_fp)
    monkeypatch.setattr(rotation_module, "V0549_AUTHORITY_FINGERPRINT", new_authority_fp)
    monkeypatch.setattr(registry_module, "V0547_ROLE_FINGERPRINTS", preserved)
    return old, new, old_keys, new_keys


def _new_journal(tmp_path: Path, *, authority_id="thronos-earn-regtest-v0548"):
    witness_path = tmp_path / "witness.sqlite3"
    witness = SQLiteWitness(witness_path, genesis=build_genesis(authority_id), initialize=True)
    journal = DurableJournal(tmp_path / "authority.sqlite3", tmp_path / "signed", witness,
                             authority_id=authority_id, epoch=1, bootstrap=True)
    return witness, journal


def _make_cert(tmp_path, monkeypatch, rotation_id="rotation-synthetic-001"):
    old, new, old_keys, new_keys = _synthetic_pair(monkeypatch)
    witness, journal = _new_journal(tmp_path)
    now = utc_now()
    quiescence = create_quiescence_attestation(journal, old, old_keys["receipt"], rotation_id=rotation_id, now=now)
    checkpoint = journal.assert_synchronized()
    certificate = create_rotation_certificate(old, new, checkpoint, quiescence, new_keys["operator"],
                                               new_keys["authority"], rotation_id=rotation_id, now=now)
    return old, new, old_keys, new_keys, witness, journal, certificate, quiescence


def test_v0549_public_registry_archive_and_role_pins():
    old = load_historical_pinned_registry(OLD_REGISTRY_PATH, OLD_PIN_PATH)
    new = load_pinned_registry(NEW_REGISTRY_PATH, NEW_PIN_PATH)
    imported = import_public_registry_zip(ARCHIVE_PATH, release="v0549")
    assert imported == new
    assert next(row for row in new["keys"] if row["role"] == "authority")["fingerprint"] == AUTHORITY_FP
    old_roles = {row["role"]: row for row in old["keys"]}
    new_roles = {row["role"]: row for row in new["keys"]}
    assert new_roles["authority"]["key_id"] == "thronos-regtest-authority-v0549"
    assert new_roles["authority"]["key_id"] != old_roles["authority"]["key_id"]
    for role, fingerprint in (("operator", OPERATOR_FP), ("receipt", RECEIPT_FP)):
        assert new_roles[role]["fingerprint"] == old_roles[role]["fingerprint"] == fingerprint
        assert new_roles[role]["key_id"] == old_roles[role]["key_id"]
    with _raises_code("REGISTRY_DOWNGRADE_REJECTED"):
        load_current_pinned_registry(NEW_REGISTRY_PATH, NEW_PIN_PATH)
    with _raises_code("REGISTRY_DOWNGRADE_REJECTED"):
        load_current_pinned_registry(OLD_REGISTRY_PATH, OLD_PIN_PATH)
    candidate = copy.deepcopy(new)
    candidate["keys"][0]["key_id"] = "attacker-replacement"
    with pytest.raises(ContractError):
        registry_module.assert_registry_role_pins(candidate, "v0549")
    assert hashlib.sha256(ARCHIVE_PATH.read_bytes()).hexdigest() == "4611076f2abae7107ab5c2239741ca4dd782d7f55587c9c08f593a257d5ecb9b"
    validate(instance=new, schema=json.loads((REPO / "docs/schemas/thronos-regtest-public-key-registry-v0.5.4.9.json").read_text()))


def test_private_public_correspondence_and_wrong_key_rejected(monkeypatch):
    old, new, old_keys, new_keys = _synthetic_pair(monkeypatch)
    authority = next(row for row in new["keys"] if row["role"] == "authority")
    assert_private_matches(new_keys["authority"], authority)
    with _raises_code("PRIVATE_PUBLIC_KEY_MISMATCH"):
        assert_private_matches(old_keys["authority"], authority)


def test_quiescence_rotation_witness_journal_migration_and_recovery(tmp_path, monkeypatch):
    old, new, old_keys, new_keys, witness, journal, cert, quiescence = _make_cert(tmp_path, monkeypatch)
    source = cert["from_checkpoint"]
    target = rotation_checkpoint(source, cert)
    assert source["status"] == "rotation_quiesced"
    assert target["epoch"] == 2 and target["sequence"] == source["sequence"] + 1
    with _raises_code("ROTATION_WITNESS_NOT_COMMITTED"):
        journal.apply_authority_rotation(cert, old, new)
    assert witness.rotate_epoch(cert, old, new) == target
    recovery = DurableJournal(tmp_path / "authority.sqlite3", tmp_path / "signed", witness,
                              authority_id=source["authority_id"], epoch=2, recovery_only=True)
    result = recovery.apply_authority_rotation(cert, old, new)
    assert result["status"] == "migrated"
    # Simulate a crash after the SQLite commit and before the anchor replace.
    anchor = {k: source[k] for k in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
    recovery.anchor_path.write_text(json.dumps(anchor), encoding="utf-8")
    replay = recovery.apply_authority_rotation(cert, old, new)
    assert replay["status"] == "already_migrated"
    recovery.close()
    active = DurableJournal(tmp_path / "authority.sqlite3", tmp_path / "signed", witness,
                            authority_id=source["authority_id"], epoch=2)
    assert active.assert_synchronized() == target
    _, _, retired_bundle, _, _ = make_bundle(old, old_keys)
    with _raises_code("REGISTRY_EPOCH_MISMATCH"):
        active.reserve(retired_bundle, old, now=utc_now(),
                       executor_id=retired_bundle["intent"]["single_executor_id"], fence=1,
                       request_id="retired-grant-after-rotation")
    proof = create_migration_attestation(cert, old, new, target, new_keys["receipt"], now=utc_now())
    assert verify_migration_attestation(proof, cert, old, new) == target
    assert witness.rotate_epoch(cert, old, new) == target  # exact certificate retry is idempotent
    active.close()
    journal.close()


def test_quiescence_recovers_both_witness_and_anchor_crash_windows(tmp_path, monkeypatch):
    old, _, old_keys, _ = _synthetic_pair(monkeypatch)
    witness, journal = _new_journal(tmp_path)
    genesis = witness.read()
    now = utc_now()
    compare_and_set = witness.compare_and_set

    def fail_before_witness_commit(expected, checkpoint):
        raise OSError("synthetic crash before witness CAS")

    monkeypatch.setattr(witness, "compare_and_set", fail_before_witness_commit)
    with pytest.raises(OSError):
        create_quiescence_attestation(journal, old, old_keys["receipt"],
                                      rotation_id="rotation-crash-before-witness", now=now)
    durable_quiescence = journal.checkpoint()
    assert durable_quiescence["status"] == "rotation_quiesced"
    assert witness.read() == genesis
    journal.close()

    monkeypatch.setattr(witness, "compare_and_set", compare_and_set)
    recovering = DurableJournal(tmp_path / "authority.sqlite3", tmp_path / "signed", witness,
                                authority_id=genesis["authority_id"], epoch=1, recovery_only=True)
    attestation = create_quiescence_attestation(recovering, old, old_keys["receipt"],
                                                rotation_id="rotation-crash-before-witness", now=utc_now())
    assert witness.read() == durable_quiescence == recovering.checkpoint()
    recovering.close()

    witness2, journal2 = _new_journal(tmp_path / "anchor-window")
    old_anchor_writer = journal2._write_anchor

    def fail_after_witness_commit(checkpoint):
        raise OSError("synthetic crash after witness CAS")

    monkeypatch.setattr(journal2, "_write_anchor", fail_after_witness_commit)
    with pytest.raises(OSError):
        create_quiescence_attestation(journal2, old, old_keys["receipt"],
                                      rotation_id="rotation-crash-after-witness", now=utc_now())
    assert witness2.read() == journal2.checkpoint()
    journal2.close()
    recovering2 = DurableJournal(tmp_path / "anchor-window" / "authority.sqlite3",
                                 tmp_path / "anchor-window" / "signed", witness2,
                                 authority_id="thronos-earn-regtest-v0548", epoch=1, recovery_only=True)
    proof = create_quiescence_attestation(recovering2, old, old_keys["receipt"],
                                          rotation_id="rotation-crash-after-witness", now=utc_now())
    assert witness2.read() == recovering2.checkpoint()
    assert proof["checkpoint_hash"] == witness2.read()["checkpoint_hash"]
    assert json.loads(recovering2.anchor_path.read_text()) == {
        key: witness2.read()[key] for key in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")
    }
    recovering2.close()
    monkeypatch.setattr(journal2, "_write_anchor", old_anchor_writer)
    journal2.close()


def test_quiescence_does_not_replace_an_already_current_anchor(tmp_path, monkeypatch):
    old, _, old_keys, _ = _synthetic_pair(monkeypatch)
    witness, journal = _new_journal(tmp_path)
    writes = []
    write_anchor = journal._write_anchor

    def counted_write(checkpoint):
        writes.append(dict(checkpoint))
        write_anchor(checkpoint)

    monkeypatch.setattr(journal, "_write_anchor", counted_write)
    create_quiescence_attestation(journal, old, old_keys["receipt"],
                                  rotation_id="rotation-no-redundant-anchor-replace", now=utc_now())
    assert len(writes) == 1
    assert writes[0]["status"] == "rotation_quiesced"
    assert witness.read() == journal.checkpoint()
    journal.close()


def test_rotation_requires_zero_pending_and_revocation_freezes_replays(tmp_path, monkeypatch):
    old, new, old_keys, new_keys = _synthetic_pair(monkeypatch)
    witness, journal = _new_journal(tmp_path)
    registry, keys, bundle, _, _ = make_bundle(old, old_keys)
    now = utc_now()
    journal.reserve(bundle, registry, now=now, executor_id=bundle["intent"]["single_executor_id"], fence=1,
                    request_id="reserve-before-rotation")
    with _raises_code("ROTATION_PENDING_AUTHORIZATIONS"):
        create_quiescence_attestation(journal, old, keys["receipt"], rotation_id="rotation-blocked", now=now)
    revoked = journal.revoke(bundle["intent"]["authorization_ref"], reason="authority-key-rotation", request_id="revoke-before-rotation")
    assert revoked["status"] == "revoked"
    with pytest.raises(ContractError):
        journal.reserve(bundle, registry, now=now, executor_id=bundle["intent"]["single_executor_id"], fence=1,
                        request_id="replay-after-revoke")
    attestation = create_quiescence_attestation(journal, old, keys["receipt"], rotation_id="rotation-unblocked", now=now)
    assert attestation["pending_count"] == 0
    with _raises_code("AUTHORITY_ROTATION_QUIESCED"):
        journal.reserve(bundle, registry, now=now, executor_id=bundle["intent"]["single_executor_id"], fence=1,
                        request_id="reserve-after-quiescence")
    journal.close()


def test_active_paths_reject_retired_grant_while_audit_verifies_history(monkeypatch):
    old, new, old_keys, new_keys = _synthetic_pair(monkeypatch)
    now = utc_now()
    registry, keys, bundle, _, unsigned = make_bundle(old, old_keys, now=now)
    raw_tx = build_witness_tx(unsigned)
    receipt_record = next(row for row in old["keys"] if row["role"] == "receipt")
    receipt = make_receipt(bundle, keys["receipt"], receipt_record, raw_tx=raw_tx, now=now)
    authority_record = next(row for row in old["keys"] if row["role"] == "authority")
    event = make_settlement_event(bundle, receipt, keys["authority"], authority_record, state="broadcast", version=2, now=now)
    audit = verify_retired_evidence_for_audit(bundle, receipt, [event], old)
    assert audit["verified"] and audit["audit_only"] and not audit["executable"]
    with _raises_code("REGISTRY_BINDING_MISMATCH"):
        verify_bundle(bundle, new, now=now)
    with _raises_code("SETTLEMENT_AUTHORITY_MISMATCH"):
        verify_settlement_event(event, new)


def test_rotation_certificate_identity_tamper_and_unknown_fields_rejected(tmp_path, monkeypatch):
    old, new, old_keys, new_keys, witness, journal, cert, quiescence = _make_cert(tmp_path, monkeypatch)
    bad = copy.deepcopy(cert)
    bad["new_authority_fingerprint"] = "sha256:" + "0" * 64
    with _raises_code("ROTATION_IDENTITY_MISMATCH"):
        verify_rotation_certificate(bad, old, new)
    bad = copy.deepcopy(cert)
    bad["unreviewed"] = True
    with _raises_code("ROTATION_CERTIFICATE_INVALID"):
        verify_rotation_certificate(bad, old, new)
    with _raises_code("PRIVATE_PUBLIC_KEY_MISMATCH"):
        create_rotation_certificate(old, new, cert["from_checkpoint"], quiescence,
                                    new_keys["operator"], old_keys["authority"],
                                    rotation_id=cert["rotation_id"], now=utc_now())
    journal.close()


def test_concurrent_reservation_and_rotation_quiescence_are_serialized(tmp_path, monkeypatch):
    old, new, old_keys, new_keys = _synthetic_pair(monkeypatch)
    for iteration in range(8):
        root = tmp_path / str(iteration)
        root.mkdir()
        witness, first = _new_journal(root)
        second_witness = SQLiteWitness(root / "witness.sqlite3")
        second = DurableJournal(root / "authority.sqlite3", root / "signed", second_witness,
                                authority_id="thronos-earn-regtest-v0548", epoch=1)
        _, _, bundle, _, _ = make_bundle(old, old_keys)
        barrier = threading.Barrier(2)
        outcomes = []

        def reserve():
            barrier.wait()
            try:
                first.reserve(bundle, old, now=utc_now(), executor_id=bundle["intent"]["single_executor_id"], fence=1,
                              request_id=f"race-reserve-{iteration}")
                outcomes.append("reserved")
            except ContractError as exc:
                outcomes.append(exc.code)

        def quiesce():
            barrier.wait()
            try:
                create_quiescence_attestation(second, old, old_keys["receipt"],
                                              rotation_id=f"race-rotation-{iteration}", now=utc_now())
                outcomes.append("quiesced")
            except ContractError as exc:
                outcomes.append(exc.code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(reserve), pool.submit(quiesce)]
            for future in futures:
                future.result(timeout=10)
        checkpoint = first.checkpoint()
        assert witness.read() == checkpoint
        assert checkpoint["status"] in {"reserved", "rotation_quiesced"}
        if checkpoint["status"] == "rotation_quiesced":
            assert "reserved" not in outcomes
            assert "quiesced" in outcomes
        else:
            assert "reserved" in outcomes
            assert "quiesced" not in outcomes
        first.close(); second.close()


def test_independent_witness_rollback_is_detected(tmp_path, monkeypatch):
    old, new, old_keys, new_keys, witness, journal, cert, quiescence = _make_cert(tmp_path, monkeypatch)
    target = witness.rotate_epoch(cert, old, new)
    journal.apply_authority_rotation(cert, old, new)
    payload = json.dumps(cert["from_checkpoint"], sort_keys=True, separators=(",", ":"))
    witness.db.execute("UPDATE witness_state SET epoch=1,sequence=?,checkpoint_hash=?,previous_checkpoint_hash=?,payload_json=? WHERE id=1",
                       (cert["from_checkpoint"]["sequence"], cert["from_checkpoint"]["checkpoint_hash"],
                        cert["from_checkpoint"]["previous_checkpoint_hash"], payload))
    with _raises_code("INDEPENDENT_CHECKPOINT_DIVERGENCE"):
        journal.assert_synchronized()
    journal.close()


def test_rotation_contract_schemas_match_synthetic_evidence(tmp_path, monkeypatch):
    old, new, old_keys, new_keys, witness, journal, cert, quiescence = _make_cert(tmp_path, monkeypatch)
    target = rotation_checkpoint(cert["from_checkpoint"], cert)
    proof = create_migration_attestation(cert, old, new, target, new_keys["receipt"], now=utc_now())
    schema_quiescence = json.loads((REPO / "docs/schemas/thronos-regtest-authority-rotation-quiescence-v0.5.4.9.json").read_text())
    schema_certificate = json.loads((REPO / "docs/schemas/thronos-regtest-authority-rotation-certificate-v0.5.4.9.json").read_text())
    schema_migration = json.loads((REPO / "docs/schemas/thronos-regtest-authority-rotation-migration-attestation-v0.5.4.9.json").read_text())
    q_sample = copy.deepcopy(quiescence)
    q_sample["receipt_key_id"], q_sample["receipt_fingerprint"] = "thronos-regtest-receipt-v0547", RECEIPT_FP
    c_sample = copy.deepcopy(cert)
    c_sample["new_registry_sha256"] = "sha256:8b3d6f4d5e67dfb5b4a32e5fbb2831498359d9df1547facb74cff48a5225f992"
    c_sample["new_authority_fingerprint"] = AUTHORITY_FP
    c_sample["operator_fingerprint"] = OPERATOR_FP
    c_sample["receipt_fingerprint"] = RECEIPT_FP
    c_sample["quiescence"] = q_sample
    m_sample = copy.deepcopy(proof)
    m_sample["registry_sha256"] = "sha256:8b3d6f4d5e67dfb5b4a32e5fbb2831498359d9df1547facb74cff48a5225f992"
    m_sample["receipt_key_id"], m_sample["receipt_fingerprint"] = "thronos-regtest-receipt-v0547", RECEIPT_FP
    validate(instance=q_sample, schema=schema_quiescence)
    validate(instance=c_sample, schema=schema_certificate)
    validate(instance=m_sample, schema=schema_migration)
    journal.close()
