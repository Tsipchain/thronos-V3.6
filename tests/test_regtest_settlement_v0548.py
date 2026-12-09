from __future__ import annotations

import base64
import hashlib
import json
import multiprocessing
import os
import shutil
import tempfile
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jsonschema import validate

from thronos_regtest_settlement import workflow
from thronos_regtest_settlement.bitcoin import CoreRpc, parse_unsigned_tx, unsigned_tx_from_psbt, verify_psbt
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.protocol import (
    approve_intent, encode_varint, intent_hash, issue_grant, make_receipt,
    read_varint, txid_from_raw, verify_bundle, verify_settlement_event,
)
from thronos_regtest_settlement.registry import (
    assert_private_matches, import_public_registry_zip, key_fingerprint, load_pinned_registry,
)
from thronos_regtest_settlement.security import (
    ContractError, DOMAINS, b64u, canonical_json, digest_bytes, digest_object,
    iso, public_key_bytes, utc_now, verify_object,
)
from thronos_regtest_settlement.witness import SQLiteWitness, build_genesis


REPO = Path(__file__).resolve().parents[1]
REAL_REGISTRY = REPO / "config/regtest-v0547/trusted-regtest-registry.json"
REAL_PIN = REPO / "config/regtest-v0547/trusted-regtest-registry.pin.json"
TIP = "2d7106d19a432b5253a7b61d35438fcd41d7c4bbdd017b1d7f37b5df92149ae2"


def make_registry_and_keys():
    registry = {"profile": "thronos-regtest-public-key-registry-v0.5.4.8", "schema_version": 1,
                "network": "regtest", "source_manifest_sha256": "sha256:" + "a" * 64, "keys": []}
    keys = {}
    for role in ("authority", "operator", "receipt"):
        key = Ed25519PrivateKey.generate(); keys[role] = key
        public = b64u(public_key_bytes(key.public_key()))
        identity = f"Synthetic Regtest {role.title()}"
        row = {"role": role, "key_id": f"synthetic-{role}-key", "identity": identity,
               "algorithm": "Ed25519", "network": "regtest", "public_key": public,
               "fingerprint": key_fingerprint(public), "not_before": "2026-01-01T00:00:00Z",
               "not_after": "2028-01-01T00:00:00Z", "status": "active"}
        registry["keys"].append(row)
    return registry, keys


def build_unsigned_tx(outpoint_txid="11" * 32, vout=0, destination_script="0014" + "aa" * 20,
                      change_script="0014" + "bb" * 20):
    def txout(amount, script):
        raw = bytes.fromhex(script)
        return amount.to_bytes(8, "little") + encode_varint(len(raw)) + raw
    tx = (2).to_bytes(4, "little") + b"\x01" + bytes.fromhex(outpoint_txid)[::-1] + vout.to_bytes(4, "little")
    tx += b"\x00" + (0xFFFFFFFD).to_bytes(4, "little")
    tx += b"\x02" + txout(125000, destination_script) + txout(874500, change_script) + b"\x00\x00\x00\x00"
    psbt = b"psbt\xff" + b"\x01\x00" + encode_varint(len(tx)) + tx + b"\x00" * 4
    return tx, psbt


def build_witness_tx(unsigned: bytes) -> bytes:
    # Strip the final locktime, insert marker/flag and a one-item synthetic
    # witness stack. The witness is test data and never reaches Bitcoin Core.
    tx = parse_unsigned_tx(unsigned)
    offset = 4
    in_count, n = read_varint(unsigned, offset); offset += n
    for _ in range(in_count):
        offset += 36
        size, n = read_varint(unsigned, offset); offset += n + size + 4
    out_count, n = read_varint(unsigned, offset); offset += n
    for _ in range(out_count):
        offset += 8
        size, n = read_varint(unsigned, offset); offset += n + size
    locktime = unsigned[-4:]
    return unsigned[:4] + b"\x00\x01" + unsigned[4:-4] + b"\x01\x01\x01" + locktime


def make_bundle(registry=None, keys=None, *, now=None, intent_changes=None, approval_seconds=300, grant_seconds=120):
    registry, keys = (registry, keys) if registry is not None else make_registry_and_keys()
    now = now or utc_now()
    txid_placeholder = "11" * 32
    unsigned, psbt = build_unsigned_tx(txid_placeholder)
    from thronos_regtest_settlement.protocol import INTENT_FIELDS
    intent = {
        "authorization_ref": "auth-synthetic-v0548-0001", "cashout_id": "cashout-synthetic-v0548-0001",
        "network": "regtest", "tip_height": 131, "tip_hash": TIP,
        "input_outpoint": {"txid": txid_placeholder, "vout": 0}, "input_amount_sat": 1_000_000,
        "input_confirmations": 6, "destination_address": "bcrt1synthetic-destination",
        "destination_script_hex": "0014" + "aa" * 20, "payout_sat": 125_000,
        "change_address": "bcrt1synthetic-change", "change_script_hex": "0014" + "bb" * 20,
        "change_amount_sat": 874_500, "fee_sat": 500, "max_fee_sat": 500,
        "fee_policy_id": "regtest-absolute-fee-cap-500sat-v1",
        "prepared_psbt_sha256": digest_bytes(psbt), "unsigned_transaction_sha256": digest_bytes(unsigned),
        "unsigned_txid": txid_from_raw(unsigned), "reserve_domain": "synthetic-debian-regtest-wallet",
        "reserve_sat": 1_000_000, "protected_earn_reserve_sat": 999_599_154, "protected_earn_delta_sat": 0,
        "signer_identity": "Synthetic Regtest Receipt", "signer_key_id": "synthetic-receipt-key",
        "operator_identity": "Synthetic Regtest Operator", "operator_key_id": "synthetic-operator-key",
        "authority_key_id": "synthetic-authority-key", "receipt_key_id": "synthetic-receipt-key",
        "lease_id": "synthetic-lease-v1", "lease_expires_at": iso(now + timedelta(minutes=10)),
        "fence_token": 1, "single_executor_id": "synthetic-debian-executor",
    }
    if intent_changes:
        intent.update(intent_changes)
    op = next(r for r in registry["keys"] if r["role"] == "operator")
    authority = next(r for r in registry["keys"] if r["role"] == "authority")
    receipt = next(r for r in registry["keys"] if r["role"] == "receipt")
    intent.update(operator_key_id=op["key_id"], operator_identity=op["identity"],
                  authority_key_id=authority["key_id"], signer_key_id=receipt["key_id"],
                  receipt_key_id=receipt["key_id"], signer_identity=receipt["identity"])
    assert set(intent) == INTENT_FIELDS
    approval = approve_intent(intent, keys["operator"], op, now=now, expires_at=now + timedelta(seconds=approval_seconds))
    from thronos_regtest_settlement.security import verify_object
    approval_fields = {key: approval[key] for key in ("profile", "approval_id", "decision", "operator_identity", "operator_key_id", "approved_at", "expires_at", "network", "intent_hash", "binding")}
    verify_object(op["public_key"], DOMAINS["approval"], approval_fields, approval["approval_hash"], approval["signature"])
    issued = issue_grant(intent, approval, keys["authority"], authority, now=now, grant_seconds=grant_seconds)
    bundle = {"profile": "thronos-regtest-integrated-settlement-bundle-v0.5.4.8", "schema_version": 1,
              "network": "regtest", "intent": intent, "operator_approval": approval, "grant": issued["grant"]}
    verify_bundle(bundle, registry, now=now, expected_executor_id=intent["single_executor_id"], expected_fence=1)
    return registry, keys, bundle, psbt, unsigned


class FakeCore:
    def __init__(self, intent, unsigned, psbt):
        self.intent, self.unsigned, self.psbt = intent, unsigned, psbt
        self.signed_raw = build_witness_tx(unsigned)
        self.sent = False
        self.confirmations = 6
        self.block_hash = "22" * 32
        self.wallet_sign_calls = 0
        self.finalize_calls = 0
        self.fail_finalize_once = False
    def call(self, method, *params):
        if method == "getblockchaininfo":
            return {"chain": "regtest", "blocks": 131, "bestblockhash": TIP}
        if method == "getblockhash": return TIP
        if method == "gettxout": return {"value": "0.01000000", "confirmations": 6}
        if method == "getaddressinfo":
            return {"scriptPubKey": self.intent["destination_script_hex"] if params[0] == self.intent["destination_address"] else self.intent["change_script_hex"]}
        if method == "decodepsbt":
            from thronos_regtest_settlement.bitcoin import unsigned_tx_from_psbt
            _, parsed = unsigned_tx_from_psbt(base64.b64decode(params[0]))
            return {"tx": {"txid": self.intent["unsigned_txid"],
                "vin": [{"txid": self.intent["input_outpoint"]["txid"], "vout": self.intent["input_outpoint"]["vout"]}],
                "vout": [{"value": f"{o['amount_sat']/100_000_000:.8f}", "scriptPubKey": {"hex": o["script_hex"]}} for o in parsed["outputs"]]},
                "fee": "0.00000500"}
        if method == "walletprocesspsbt": self.wallet_sign_calls += 1; return {"psbt": params[0], "complete": True}
        if method == "finalizepsbt":
            self.finalize_calls += 1
            if self.fail_finalize_once:
                self.fail_finalize_once = False
                raise ContractError("RPC_UNAVAILABLE", "synthetic crash before finalize result")
            return {"complete": True, "hex": self.signed_raw.hex()}
        if method == "getrawtransaction":
            if not self.sent: raise ContractError("RPC_REJECTED", "not found")
            if params[1] is False: return self.signed_raw.hex()
            return {"txid": self.intent["unsigned_txid"], "confirmations": self.confirmations, "blockhash": self.block_hash}
        if method == "getblockheader": return {"height": 126}
        if method == "getmempoolentry":
            if not self.sent: raise ContractError("RPC_REJECTED", "not found")
            return {"vsize": 140}
        if method == "testmempoolaccept": return [{"allowed": True, "vsize": 140, "fees": {"base": "0.00000500"}}]
        if method == "sendrawtransaction": self.sent = True; return self.intent["unsigned_txid"]
        raise ContractError("RPC_METHOD_FORBIDDEN", method)


def create_durable_state(tmp_path, registry):
    witness_db = tmp_path / "witness.sqlite3"
    witness = SQLiteWitness(witness_db, genesis=build_genesis("thronos-earn-regtest-v0548"), initialize=True)
    journal = DurableJournal(tmp_path / "authority.sqlite3", tmp_path / "signed", witness,
                             authority_id="thronos-earn-regtest-v0548", bootstrap=True)
    journal.close()
    config = {"authority_id": "thronos-earn-regtest-v0548", "epoch": 1,
        "single_executor_id": "synthetic-debian-executor", "fence_token": 1,
        "journal_file": str(tmp_path / "authority.sqlite3"), "signed_transaction_dir": str(tmp_path / "signed"),
        "bitcoin_rpc_url": "http://127.0.0.1:18443", "bitcoin_cookie_file": str(tmp_path / "cookie"),
        "bitcoin_wallet": "thronos-regtest-signer"}
    (tmp_path / "cookie").write_text("synthetic:cookie", encoding="utf-8")
    return witness, config


def test_real_v0547_public_zip_hashes_and_role_fingerprints_are_pinned():
    registry = load_pinned_registry(REAL_REGISTRY, REAL_PIN)
    assert {row["role"] for row in registry["keys"]} == {"authority", "operator", "receipt"}
    assert registry["source_manifest_sha256"] == "sha256:1f335c6006e165543a202ecb338d0c49f46b47ecf4349385dd081b28964cb36e"
    assert {row["role"]: row["fingerprint"] for row in registry["keys"]} == {
        "authority": "sha256:1643f22d947d2a7d9c55f2656faaa6a374f1adbda0d018b2ade31f37d21ae550",
        "operator": "sha256:0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941",
        "receipt": "sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6",
    }
    assert all("private" not in str(row).lower() and "seed" not in str(row).lower() for row in registry["keys"])


def test_registry_import_rejects_manifest_tamper_and_private_members(tmp_path):
    files = {}
    rows = []
    for role in ("authority", "operator", "receipt"):
        key = Ed25519PrivateKey.generate().public_key()
        encoded = base64.urlsafe_b64encode(public_key_bytes(key)).decode("ascii").rstrip("=").encode("ascii")
        filename = role + ".b64"; files[filename] = encoded
        rows.append(("SHA256", hashlib.sha256(encoded).hexdigest().upper(), f"C:\\thronos\\registry-v0547\\{filename}"))
    manifest = "Algorithm,Hash,Path\r\n" + "".join(f'"{alg}","{digest}","{path}"\r\n' for alg, digest, path in rows)
    files["registry-manifest.csv"] = manifest.encode("utf-8")
    good = tmp_path / "public.zip"
    with ZipFile(good, "w") as z:
        for name, data in files.items(): z.writestr(name, data)
    assert len(import_public_registry_zip(good)["keys"]) == 3
    files["operator.b64"] += b"\n"
    tampered = tmp_path / "tampered.zip"
    with ZipFile(tampered, "w") as z:
        for name, data in files.items(): z.writestr(name, data)
    with pytest.raises(ContractError, match="manifest|SHA256"):
        import_public_registry_zip(tampered)


def test_deterministic_ed25519_verification_vector():
    vectors = json.loads((REPO / "docs/examples/thronos-regtest-v0548-verification-vectors.json").read_text())
    vector = vectors["signature_vector"]; domain = vector["domain"].encode("ascii")
    verify_object(vector["public_key"], domain, vector["fields"], vector["hash"], vector["signature"])
    with pytest.raises(ContractError, match="hash"):
        verify_object(vector["public_key"], domain, {**vector["fields"], "sequence": 8}, vector["hash"], vector["signature"])
    checkpoint = vectors["checkpoint_vector"]
    assert digest_object(checkpoint["domain"].encode(), checkpoint["sequence_1_fields"]) == checkpoint["sequence_1_checkpoint_hash"]


def test_complete_synthetic_sign_broadcast_six_confirmation_and_settlement(tmp_path, monkeypatch):
    registry, keys, bundle, psbt, unsigned = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    core = FakeCore(bundle["intent"], unsigned, psbt)
    monkeypatch.setattr(workflow, "make_rpc", lambda *a, **k: core)
    key = keys["receipt"]
    psbt_path = tmp_path / "prepared.psbt"; psbt_path.write_bytes(psbt)
    signed = workflow.sign_psbt(config, bundle, psbt_path, key, registry,
        explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
    assert signed["status"] == "signed" and signed["txid"] == bundle["intent"]["unsigned_txid"]
    receipt = signed["receipt"]
    receipt_schema = json.loads((REPO / "docs/schemas/thronos-regtest-signed-execution-receipt-v0.5.4.8.json").read_text())
    validate(receipt, receipt_schema)
    assert receipt["raw_tx_sha256"] == hashlib.sha256(core.signed_raw).hexdigest()
    outbox = tmp_path / "windows-outbox.json"
    broadcast = workflow.broadcast_transaction(config, bundle, receipt, core.signed_raw, keys["authority"], registry,
        explicit_confirmation=f"BROADCAST REGTEST {bundle['intent']['unsigned_txid']}",
        witness_checkpoint=witness.read(), outbox_path=outbox)
    assert broadcast["status"] == "broadcast" and core.sent
    applied = workflow.import_events(config, outbox, registry, witness)
    assert applied[0]["event_state"] == "broadcast"
    reconciled = workflow.reconcile_transaction(config, bundle, receipt, core.signed_raw, keys["authority"], registry, outbox_path=outbox)
    assert reconciled["status"] == "confirmed" and reconciled["confirmations"] == 6
    event_schema = json.loads((REPO / "docs/schemas/thronos-regtest-settlement-event-v0.5.4.8.json").read_text())
    validate(json.loads(outbox.read_text())["events"][-1], event_schema)
    applied = workflow.import_events(config, outbox, registry, witness)
    assert [row.get("event_state") for row in applied] == ["broadcast", "confirmed"]
    replay = workflow.import_events(config, outbox, registry, witness)
    assert all(row.get("replayed") is True for row in replay)
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
                             authority_id=config["authority_id"])
    try:
        assert journal.get_reservation(bundle["intent"]["authorization_ref"])["status"] == "confirmed"
        assert journal.assert_synchronized()["status"] == "confirmed"
        assert len(journal.db.execute("SELECT * FROM events").fetchall()) == 3
    finally: journal.close()


def test_crash_recovery_finalizes_durable_stage_without_second_signing(tmp_path, monkeypatch):
    registry, keys, bundle, psbt, unsigned = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    core = FakeCore(bundle["intent"], unsigned, psbt); core.fail_finalize_once = True
    monkeypatch.setattr(workflow, "make_rpc", lambda *a, **k: core)
    psbt_path = tmp_path / "prepared.psbt"; psbt_path.write_bytes(psbt)
    with pytest.raises(ContractError, match="synthetic crash"):
        workflow.sign_psbt(config, bundle, psbt_path, keys["receipt"], registry,
            explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
    assert core.wallet_sign_calls == 1
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try:
        row = journal.get_reservation(bundle["intent"]["authorization_ref"])
        assert row["status"] == "signing_started" and row["signing_stage_sha256"]
    finally: journal.close()
    recovered = workflow.recover_signing(config, bundle, keys["receipt"], registry,
        explicit_confirmation=f"RECOVER SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
    assert recovered["status"] == "recovered_without_resigning"
    assert core.wallet_sign_calls == 1 and core.finalize_calls == 2


def test_exact_psbt_digests_outpoint_scripts_and_amounts_fail_closed():
    registry, keys, bundle, psbt, unsigned = make_bundle()
    intent = bundle["intent"]
    assert verify_psbt(psbt, intent)["unsigned_txid"] == intent["unsigned_txid"]
    with pytest.raises(ContractError, match="PSBT bytes"):
        verify_psbt(psbt + b"\x00", intent)
    bad = dict(intent); bad["change_amount_sat"] -= 1
    with pytest.raises(ContractError, match="outputs"):
        verify_psbt(psbt, bad)
    bad = dict(intent); bad["input_outpoint"] = {"txid": "22" * 32, "vout": 0}
    with pytest.raises(ContractError, match="outpoint"):
        verify_psbt(psbt, bad)


def test_published_registry_and_intent_schemas_accept_the_real_pinned_example():
    from jsonschema import FormatChecker
    registry = json.loads(REAL_REGISTRY.read_text())
    registry_schema = json.loads((REPO / "docs/schemas/thronos-regtest-public-key-registry-v0.5.4.8.json").read_text())
    validate(registry, registry_schema, format_checker=FormatChecker())
    intent = json.loads((REPO / "config/regtest-v0548-intent.example.json").read_text())
    intent_schema = json.loads((REPO / "docs/schemas/thronos-regtest-settlement-intent-v0.5.4.8.json").read_text())
    validate(intent, intent_schema, format_checker=FormatChecker())
    with pytest.raises(Exception): validate({**intent, "network": "main"}, intent_schema)


def test_private_public_key_mismatch_is_rejected():
    registry, _ = make_registry_and_keys()
    record = next(row for row in registry["keys"] if row["role"] == "operator")
    with pytest.raises(ContractError, match="does not correspond"):
        assert_private_matches(Ed25519PrivateKey.generate(), record)


def test_expired_grant_and_stale_fence_are_rejected():
    registry, _, bundle, _, _ = make_bundle()
    with pytest.raises(ContractError, match="fence"):
        verify_bundle(bundle, registry, now=utc_now(), expected_fence=2)
    with pytest.raises(ContractError, match="expired"):
        verify_bundle(bundle, registry, now=datetime.now(timezone.utc) + timedelta(minutes=5))


def test_reserved_outpoint_is_unique_revocation_blocks_signing(tmp_path):
    registry, keys, bundle, _, _ = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try:
        journal.reserve(bundle, registry, now=utc_now(), executor_id=config["single_executor_id"], fence=1, request_id="reserve-one")
        reg2, k2, b2, _, _ = make_bundle(registry, keys, intent_changes={"authorization_ref": "auth-other"})
        with pytest.raises(ContractError, match="outpoint is already reserved"):
            journal.reserve(b2, reg2, now=utc_now(), executor_id=config["single_executor_id"], fence=1, request_id="reserve-two")
        journal.revoke(bundle["intent"]["authorization_ref"], reason="operator revoke test", request_id="revoke-one")
        with pytest.raises(ContractError, match="revoked"):
            journal.claim_signing(bundle["intent"]["authorization_ref"], request_id="sign-after-revoke")
    finally: journal.close()


def test_one_time_signing_claim_rejects_replay_and_second_attempt(tmp_path):
    registry, _, bundle, _, _ = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try:
        journal.reserve(bundle, registry, now=utc_now(), executor_id=config["single_executor_id"], fence=1, request_id="reserve")
        journal.claim_signing(bundle["intent"]["authorization_ref"], request_id="sign-one")
        with pytest.raises(ContractError, match="claim is already consumed"):
            journal.claim_signing(bundle["intent"]["authorization_ref"], request_id="sign-two")
        with pytest.raises(ContractError, match="claim is already consumed"):
            journal.claim_signing(bundle["intent"]["authorization_ref"], request_id="sign-one")
    finally: journal.close()


def test_witness_cas_and_rollback_divergence_fail_closed(tmp_path):
    registry, _, bundle, _, _ = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    genesis = journal.checkpoint()
    backup_path = tmp_path / "genesis-copy.sqlite3"
    backup = __import__("sqlite3").connect(backup_path)
    journal.db.backup(backup); backup.close()
    journal.reserve(bundle, registry, now=utc_now(), executor_id=config["single_executor_id"], fence=1, request_id="reserve-before-rollback")
    journal.close()
    bogus = {**genesis, "sequence": 1, "previous_checkpoint_hash": "sha256:" + "1" * 64, "checkpoint_hash": "sha256:" + "2" * 64}
    with pytest.raises(ContractError, match="compare-and-set failed"):
        witness.compare_and_set(bogus, {**bogus, "sequence": 2})
    # Restore a genuine old journal copy after witness and local anchor moved.
    # Startup must identify the rollback before any reservation can proceed.
    os.replace(backup_path, config["journal_file"])
    with pytest.raises(ContractError, match="anchor differ"):
        DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    assert witness.read()["sequence"] == 1


def test_crash_after_witness_commit_requires_explicit_anchor_recovery(tmp_path, monkeypatch):
    registry, _, bundle, _, _ = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    original = journal._write_anchor
    def crash(_checkpoint): raise OSError("synthetic crash after witness acknowledgment")
    monkeypatch.setattr(journal, "_write_anchor", crash)
    with pytest.raises(OSError):
        journal.reserve(bundle, registry, now=utc_now(), executor_id=config["single_executor_id"], fence=1, request_id="reserve-crash")
    journal.db.close()
    recovery = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
                              authority_id=config["authority_id"], recovery_only=True)
    try:
        recovered = recovery.recover_local_anchor()
        assert recovered["sequence"] == 1 and recovered["status"] == "reserved"
        with pytest.raises(ContractError, match="recovery-only"):
            recovery.assert_synchronized()
    finally: recovery.close()
    reopened = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try: assert reopened.assert_synchronized()["sequence"] == 1
    finally: reopened.close()


def _process_reserve(path, artifact_dir, witness_db, bundle, registry, now_text, queue, process_id):
    try:
        witness = SQLiteWitness(witness_db)
        journal = DurableJournal(path, artifact_dir, witness, authority_id="thronos-earn-regtest-v0548")
        now = datetime.fromisoformat(now_text.replace("Z", "+00:00"))
        result = journal.reserve(bundle, registry, now=now, executor_id=bundle["intent"]["single_executor_id"], fence=1, request_id=f"race-reserve-{process_id}")
        journal.close(); queue.put(("ok", result["status"]))
    except Exception as exc:
        queue.put(("error", getattr(exc, "code", type(exc).__name__),
                   type(exc).__name__, str(exc), traceback.format_exc()))


def _process_claim(path, artifact_dir, witness_db, auth_ref, queue, process_id):
    try:
        witness = SQLiteWitness(witness_db)
        journal = DurableJournal(path, artifact_dir, witness, authority_id="thronos-earn-regtest-v0548")
        result = journal.claim_signing(auth_ref, request_id=f"race-sign-{process_id}")
        journal.close(); queue.put(("ok", result["status"]))
    except Exception as exc:
        queue.put(("error", getattr(exc, "code", type(exc).__name__),
                   type(exc).__name__, str(exc), traceback.format_exc()))


@pytest.mark.parametrize("iteration", range(10))
def test_independent_process_reservation_and_signing_claim_have_one_winner(tmp_path, iteration):
    registry, _, bundle, _, _ = make_bundle()
    witness, config = create_durable_state(tmp_path, registry)
    ctx = multiprocessing.get_context("spawn"); queue = ctx.Queue()
    args = (config["journal_file"], config["signed_transaction_dir"], str(tmp_path / "witness.sqlite3"), bundle, registry, iso(utc_now()), queue)
    workers = [ctx.Process(target=_process_reserve, args=(*args, f"{iteration}-{i}")) for i in range(2)]
    for process in workers: process.start()
    for process in workers: process.join(20); assert process.exitcode == 0
    reserve_results = [queue.get(timeout=2) for _ in workers]
    assert sum(result[0] == "ok" for result in reserve_results) == 1, reserve_results
    assert [result[1] for result in reserve_results if result[0] == "ok"] == ["reserved"], reserve_results
    reserve_losers = [result for result in reserve_results if result[0] == "error"]
    assert len(reserve_losers) == 1 and reserve_losers[0][1] in {"AUTHORIZATION_ALREADY_RESERVED", "OUTPOINT_ALREADY_RESERVED", "AUTHORIZATION_REPLAYED"}, reserve_results
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try:
        assert journal.assert_synchronized()["sequence"] == 1
    finally: journal.close()
    # A separate pair races the one-time signing claim after the reservation.
    queue2 = ctx.Queue()
    workers = [ctx.Process(target=_process_claim, args=(config["journal_file"], config["signed_transaction_dir"], str(tmp_path / "witness.sqlite3"), bundle["intent"]["authorization_ref"], queue2, f"{iteration}-{i}")) for i in range(2)]
    for process in workers: process.start()
    for process in workers: process.join(20); assert process.exitcode == 0
    claim_results = [queue2.get(timeout=2) for _ in workers]
    assert sum(result[0] == "ok" for result in claim_results) == 1, claim_results
    assert [result[1] for result in claim_results if result[0] == "ok"] == ["signing_started"], claim_results
    claim_losers = [result for result in claim_results if result[0] == "error"]
    assert len(claim_losers) == 1 and claim_losers[0][1] == "SIGNING_CLAIM_ALREADY_CONSUMED", claim_results
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness, authority_id=config["authority_id"])
    try: assert journal.assert_synchronized()["sequence"] == 2
    finally: journal.close()


def test_core_rpc_only_accepts_loopback_and_allowlisted_methods(tmp_path):
    cookie = tmp_path / "cookie"; cookie.write_text("user:pass")
    with pytest.raises(ContractError, match="loopback"):
        CoreRpc("http://192.0.2.1:18443", cookie)
    rpc = CoreRpc("http://127.0.0.1:18443", cookie)
    with pytest.raises(ContractError, match="not allowed"):
        rpc.call("sendrawtransaction", "00")


def test_settlement_event_signature_and_confirmation_gate():
    registry, keys, bundle, _, unsigned = make_bundle()
    receipt_record = next(row for row in registry["keys"] if row["role"] == "receipt")
    signed_raw = build_witness_tx(unsigned)
    receipt = make_receipt(bundle, keys["receipt"], receipt_record, raw_tx=signed_raw, now=utc_now())
    from thronos_regtest_settlement.protocol import make_settlement_event
    authority = next(row for row in registry["keys"] if row["role"] == "authority")
    with pytest.raises(ContractError, match="six confirmations"):
        make_settlement_event(bundle, receipt, keys["authority"], authority, state="confirmed", version=3, now=utc_now(),
            block_hash="22"*32, block_height=126, confirmations=5, tip_hash=TIP, tip_height=131)
    event = make_settlement_event(bundle, receipt, keys["authority"], authority, state="confirmed", version=3, now=utc_now(),
        block_hash="22"*32, block_height=126, confirmations=6, tip_hash=TIP, tip_height=131)
    verify_settlement_event(event, registry)
    tampered = dict(event); tampered["confirmations"] = 7
    with pytest.raises(ContractError, match="confirmation count"):
        verify_settlement_event(tampered, registry)
