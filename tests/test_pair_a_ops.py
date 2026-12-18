import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

import pair_a_ops.health as health
import pair_a_ops.transport as transport
from pair_a_ops.backup import copy_verified
from pair_a_ops.locking import process_lock
from thronos_regtest_settlement.security import ContractError
from thronos_regtest_settlement.witness import SQLiteWitness
from test_regtest_fresh_genesis_v0550 import _registry, _authorization, _initialize, _config


@pytest.fixture
def state(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch)
    auth = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, auth)
    journal.close()
    cfg = _config(tmp_path)
    cfg.update(network="regtest", epoch=1, reader={})
    monkeypatch.setattr(health, "make_registry", lambda _: registry)
    monkeypatch.setattr(transport, "ReadOnlyWitnessClient", lambda **_: witness)
    monkeypatch.setattr(health, "check_controls", lambda _: None)
    monkeypatch.setattr(health, "check_chain", lambda _: {"height": 131})
    yield cfg, registry, witness
    witness.db.close()


def test_restart_is_readonly_and_preserves_checkpoint(state):
    cfg, _, witness = state
    before = witness.read()
    result = health.inspect(cfg, "signer")
    assert result["sequence"] == before["sequence"]
    assert result["pending"] == 0
    assert witness.read() == before
    assert health.inspect(cfg, "signer") == result


def test_witness_outage_and_rollback_fail_closed(state, monkeypatch):
    cfg, _, witness = state
    cfg["reader"] = {}
    monkeypatch.setattr(transport, "ReadOnlyWitnessClient", lambda **_: type("W", (), {"read": lambda self: {}})())
    with pytest.raises(ContractError, match="operational check failed"):
        health.inspect(cfg, "signer")
    monkeypatch.setattr(transport, "ReadOnlyWitnessClient", lambda **_: type("W", (), {
        "read": lambda self: (_ for _ in ()).throw(TimeoutError())})())
    with pytest.raises(TimeoutError):
        health.inspect(cfg, "signer")
    assert witness.read()["sequence"] >= 1


def test_registry_substitution_and_missing_state_fail(state, tmp_path, monkeypatch):
    cfg, _, _ = state
    monkeypatch.setattr(health, "registry_sha256", lambda _: "bad")
    with pytest.raises(ContractError):
        health.inspect(cfg, "signer")
    with pytest.raises(ContractError):
        health.readonly(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_interrupted_claim_never_retries(state):
    cfg, registry, _ = state
    with sqlite3.connect(cfg["journal_file"]) as db:
        db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("a", "b", "c", "d", "signing_started", "{}", "{}", None, None, None, None, "t", "t", None))
    with pytest.raises(ContractError) as error:
        health.inspect(cfg, "signer")
    assert error.value.code == "MANUAL_RECOVERY_REQUIRED"


def test_backup_restore_never_overwrites_or_rolls_back_state(state, tmp_path):
    cfg, _, _ = state
    backup = tmp_path / "backup.db"
    hashes = copy_verified(cfg["journal_file"], backup)
    restored = tmp_path / "restored.db"
    assert copy_verified(backup, restored, hashes["sha256"], hashes["schema_sha256"])["schema_sha256"] == hashes["schema_sha256"]
    with pytest.raises(FileExistsError):
        copy_verified(backup, restored)
    with pytest.raises(ValueError):
        copy_verified(backup, tmp_path / "bad.db", "0" * 64, hashes["schema_sha256"])
    with pytest.raises(ValueError):
        copy_verified(backup, tmp_path / "bad.db", hashes["sha256"], "0" * 64)
    assert not (tmp_path / "bad.db").exists()


def test_witness_schema_pin_detects_additive_drift(tmp_path):
    path = tmp_path / "w.db"
    witness = SQLiteWitness(path)
    witness.db.close()
    assert health.schema_digest(path) == health.WITNESS_SCHEMA_SHA256
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unexpected (id INTEGER)")
    assert health.schema_digest(path) != health.WITNESS_SCHEMA_SHA256


def test_journal_schema_drift_blocks_restart(state):
    cfg, _, _ = state
    with sqlite3.connect(cfg["journal_file"]) as db:
        db.execute("CREATE TABLE unreviewed_migration (id INTEGER)")
    with pytest.raises(ContractError) as error:
        health.inspect(cfg, "signer")
    assert error.value.code == "JOURNAL_SCHEMA_MISMATCH"


def test_missing_witness_never_creates_genesis(tmp_path, monkeypatch):
    cfg = {"network": "regtest", "epoch": 1, "witness_database": str(tmp_path / "missing.db")}
    monkeypatch.setattr(health, "make_registry", lambda _: {})
    with pytest.raises(ContractError):
        health.witness_preflight(cfg)
    assert not (tmp_path / "missing.db").exists()


def test_witness_boot_requires_independent_journal(state, monkeypatch):
    import pair_a_ops.peer as peer
    cfg, _, witness = state
    cfg["witness_database"] = str(witness.path)
    cfg["journal_peer"] = {}
    monkeypatch.setattr(peer, "JournalPeerClient", lambda **_: type("Peer", (), {"read": lambda self: witness.read()})())
    assert health.witness_preflight(cfg) == witness.read()
    monkeypatch.setattr(peer, "JournalPeerClient", lambda **_: type("Peer", (), {"read": lambda self: {}})())
    with pytest.raises(ContractError) as error:
        health.witness_preflight(cfg)
    assert error.value.code == "PEER_CHECKPOINT_MISMATCH"


def test_readonly_reader_cannot_post_or_access_other_paths(tmp_path):
    import hashlib
    class Base:
        def _write(self, status, body):
            return status
        def do_POST(self):
            return 201
    server = type("Server", (), {"RequestHandlerClass": Base})()
    cert = b"synthetic reader certificate"
    transport.restrict_reader(server, tmp_path / "absent", hashlib.sha256(cert).hexdigest())
    handler = server.RequestHandlerClass()
    handler.connection = type("Connection", (), {"getpeercert": lambda self, **kw: cert})()
    handler.path = "/v1/checkpoint"
    assert handler.do_POST() == 403
    handler.path = "/v1/anything"
    assert handler.do_GET() == 404
    assert not (tmp_path / "absent").exists()


def test_signed_restart_requires_durable_receipt(tmp_path, monkeypatch):
    from thronos_regtest_settlement import workflow
    from thronos_regtest_settlement.security import utc_now
    from test_regtest_fresh_genesis_v0550 import _fresh_bundle
    from test_regtest_settlement_v0548 import FakeCore
    registry, keys, old_bundle, psbt, unsigned = _registry(monkeypatch)
    witness, journal = _initialize(tmp_path, registry, keys, _authorization(registry, keys))
    journal.close()
    cfg = _config(tmp_path)
    cfg.update(network="regtest", epoch=1, reader={})
    bundle = _fresh_bundle(registry, keys, old_bundle)
    core = FakeCore(bundle["intent"], unsigned, psbt)
    monkeypatch.setattr(workflow, "make_rpc", lambda *a, **k: core)
    path = tmp_path / "fixture.psbt"
    path.write_bytes(psbt)
    workflow.sign_psbt(cfg, bundle, path, keys["receipt"], registry,
        explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
    monkeypatch.setattr(health, "make_registry", lambda _: registry)
    monkeypatch.setattr(transport, "ReadOnlyWitnessClient", lambda **_: witness)
    monkeypatch.setattr(health, "check_controls", lambda _: None)
    monkeypatch.setattr(health, "check_chain", lambda _: {"height": 131})
    assert health.inspect(cfg, "signer")["pending"] == 1
    with sqlite3.connect(cfg["journal_file"]) as db:
        db.execute("UPDATE reservations SET receipt_json=NULL")
    with pytest.raises(ContractError):
        health.inspect(cfg, "signer")
    assert core.wallet_sign_calls == 1 and not core.sent
    witness.db.close()


def test_process_lock_excludes_other_process_and_releases(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"0")
    code = "from pair_a_ops.locking import process_lock; import sys;\nwith process_lock(sys.argv[1]): pass"
    with process_lock(lock):
        other = subprocess.run([sys.executable, "-c", code, str(lock)], capture_output=True)
        assert other.returncode != 0
    assert subprocess.run([sys.executable, "-c", code, str(lock)], capture_output=True).returncode == 0


def test_deterministic_archives_and_manifest(tmp_path):
    from scripts.build_pair_a_ops import build
    import hashlib
    import tarfile
    import zipfile
    a, b = tmp_path / "a", tmp_path / "b"
    build(a); build(b)
    for path in a.iterdir():
        assert path.read_bytes() == (b / path.name).read_bytes()
        if path.name.endswith(".sha256"):
            continue
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as z:
                assert all(entry.create_system == 3 for entry in z.infolist())
                files = {n: z.read(n) for n in z.namelist()}
        else:
            with tarfile.open(path) as tar:
                files = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        manifest = json.loads(files.pop("manifest.json"))
        assert set(files) == set(manifest["files"])
        assert all(hashlib.sha256(data).hexdigest() == manifest["files"][n] for n, data in files.items())
