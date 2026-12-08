from __future__ import annotations

import copy
import json
from datetime import timedelta

import pytest

from thronos_regtest_settlement import security, workflow
from thronos_regtest_settlement.protocol import make_receipt
from thronos_regtest_settlement.registry import key_for_role
from thronos_regtest_settlement.security import ContractError, digest_object, utc_now
from thronos_regtest_settlement.witness import read_checkpoint_readonly
from test_regtest_settlement_v0548 import FakeCore, create_durable_state, make_bundle

_UNSET = object()


def _expired_signed_case(tmp_path, monkeypatch):
    grant_start = utc_now() - timedelta(minutes=5)
    registry, keys, bundle, psbt, unsigned = make_bundle(now=grant_start, grant_seconds=120)
    witness, config = create_durable_state(tmp_path, registry)
    core = FakeCore(bundle["intent"], unsigned, psbt)
    monkeypatch.setattr(workflow, "make_rpc", lambda *args, **kwargs: core)
    monkeypatch.setattr(security, "utc_now", lambda: grant_start + timedelta(seconds=30))
    psbt_path = tmp_path / "prepared.psbt"
    psbt_path.write_bytes(psbt)
    signed = workflow.sign_psbt(
        config, bundle, psbt_path, keys["receipt"], registry,
        explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness,
    )
    assert signed["status"] == "signed"
    assert signed["receipt"]["issued_at"] < bundle["grant"]["expires_at"]
    monkeypatch.setattr(security, "utc_now", lambda: grant_start + timedelta(seconds=180))
    return registry, keys, bundle, witness, config, core, signed


def _broadcast(case, *, receipt=None, raw_tx=None, checkpoint=_UNSET, config=None, registry=None,
               confirmation=None, outbox=None):
    registry0, keys, bundle, witness, config0, core, signed = case
    registry = registry or registry0
    config = config or config0
    receipt = receipt or signed["receipt"]
    raw_tx = core.signed_raw if raw_tx is None else raw_tx
    checkpoint = witness.read() if checkpoint is _UNSET else checkpoint
    outbox = outbox or (witness.path.parent / "windows-outbox.json")
    return workflow.broadcast_transaction(
        config, bundle, receipt, raw_tx, keys["authority"], registry,
        explicit_confirmation=confirmation or f"BROADCAST REGTEST {bundle['intent']['unsigned_txid']}",
        witness_checkpoint=checkpoint, outbox_path=outbox,
    )


def test_delayed_offline_broadcast_accepts_receipt_and_signed_checkpoint_inside_original_window(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    assert witness.read()["status"] == "signed"
    assert witness.read()["event_id"] == signed["receipt"]["receipt_id"]
    calls = []
    original = core.call

    def tracked(method, *params):
        calls.append(method)
        return original(method, *params)

    monkeypatch.setattr(core, "call", tracked)
    result = _broadcast(case)
    assert result["status"] == "broadcast"
    assert core.sent is True
    assert calls.index("testmempoolaccept") < calls.index("sendrawtransaction")
    assert core.wallet_sign_calls == 1  # broadcast did not ask Core to sign again


def test_broadcast_replay_is_idempotent_after_witness_commits_the_event(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    outbox = tmp_path / "windows-outbox.json"
    first = _broadcast(case, outbox=outbox)
    assert first["status"] == "broadcast"
    assert workflow.import_events(config, outbox, registry, witness)[0]["event_state"] == "broadcast"
    calls_before = core.wallet_sign_calls
    replay = _broadcast(case, checkpoint=witness.read(), outbox=outbox)
    assert replay["replayed"] is True
    assert core.wallet_sign_calls == calls_before


def test_delayed_broadcast_requires_matching_human_confirmation_after_mempool_check(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    _, _, bundle, _, _, core, _ = case
    calls = []
    original = core.call

    def tracked(method, *params):
        calls.append(method)
        return original(method, *params)

    monkeypatch.setattr(core, "call", tracked)
    with pytest.raises(ContractError) as exc:
        _broadcast(case, confirmation="BROADCAST REGTEST 0000000000000000")
    assert exc.value.code == "OPERATOR_CONFIRMATION_MISMATCH"
    assert "testmempoolaccept" in calls
    assert "sendrawtransaction" not in calls
    assert core.sent is False
    assert core.wallet_sign_calls == 1


@pytest.mark.parametrize("mutation", ["executor", "fence", "bundle", "registry"])
def test_delayed_broadcast_rejects_authorization_or_registry_substitution(tmp_path, monkeypatch, mutation):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    if mutation == "executor":
        config = {**config, "single_executor_id": "other-executor"}
    elif mutation == "fence":
        config = {**config, "fence_token": 2}
    elif mutation == "bundle":
        bundle = copy.deepcopy(bundle)
        bundle["intent"]["payout_sat"] += 1
    else:
        registry = copy.deepcopy(registry)
        registry["keys"] = [row for row in registry["keys"] if row["role"] != "receipt"]
    case = (registry, keys, bundle, witness, config, core, signed)
    with pytest.raises(ContractError):
        _broadcast(case, registry=registry, config=config)
    assert core.sent is False


def test_broadcast_rejects_receipt_outside_original_grant_window_even_if_signed(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    receipt_record = key_for_role(registry, "receipt")
    late_receipt = make_receipt(bundle, keys["receipt"], receipt_record, raw_tx=core.signed_raw,
                                now=utc_now())
    with pytest.raises(ContractError) as exc:
        _broadcast(case, receipt=late_receipt)
    assert exc.value.code == "SIGNED_RECEIPT_OUTSIDE_GRANT_WINDOW"
    assert core.sent is False


def test_broadcast_rejects_raw_transaction_digest_or_receipt_signature_mismatch(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    altered_raw = core.signed_raw[:-1] + bytes([core.signed_raw[-1] ^ 1])
    with pytest.raises(ContractError):
        _broadcast(case, raw_tx=altered_raw)
    altered_receipt = dict(signed["receipt"])
    altered_receipt["raw_tx_sha256"] = "0" * 64
    with pytest.raises(ContractError):
        _broadcast(case, receipt=altered_receipt)
    assert core.sent is False


@pytest.mark.parametrize("mutation", ["missing", "hash", "revoked", "rollback", "signing_journal_hash"])
def test_broadcast_fails_closed_for_missing_revoked_or_divergent_witness_evidence(tmp_path, monkeypatch, mutation):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    checkpoint = witness.read()
    if mutation == "missing":
        checkpoint = None
    elif mutation == "hash":
        checkpoint = {**checkpoint, "checkpoint_hash": "sha256:" + "0" * 64}
    elif mutation == "revoked":
        checkpoint = dict(checkpoint)
        checkpoint["status"] = "revoked"
        checkpoint["event_id"] = "revoke:synthetic"
        checkpoint["journal_hash"] = digest_object(workflow.JOURNAL_DOMAIN, {
            "operation": "revoked", "authorization_ref": bundle["intent"]["authorization_ref"],
            "reason": "synthetic revocation", "previous": checkpoint["previous_checkpoint_hash"],
        })
        checkpoint["checkpoint_hash"] = digest_object(workflow.JOURNAL_DOMAIN,
            {key: value for key, value in checkpoint.items() if key != "checkpoint_hash"})
    elif mutation == "signing_journal_hash":
        checkpoint = dict(checkpoint)
        checkpoint["journal_hash"] = "sha256:" + "0" * 64
        checkpoint["checkpoint_hash"] = digest_object(workflow.JOURNAL_DOMAIN,
            {key: value for key, value in checkpoint.items() if key != "checkpoint_hash"})
    else:
        checkpoint = dict(checkpoint)
        checkpoint["sequence"] -= 1
        checkpoint["checkpoint_hash"] = digest_object(workflow.JOURNAL_DOMAIN,
            {key: value for key, value in checkpoint.items() if key != "checkpoint_hash"})
    with pytest.raises(ContractError):
        _broadcast(case, checkpoint=checkpoint)
    assert core.sent is False


def test_broadcast_rejects_invalid_existing_settlement_event_instead_of_replaying(tmp_path, monkeypatch):
    case = _expired_signed_case(tmp_path, monkeypatch)
    registry, keys, bundle, witness, config, core, signed = case
    outbox = tmp_path / "windows-outbox.json"
    first = _broadcast(case, outbox=outbox)
    data = json.loads(outbox.read_text())
    data["events"][0]["txid"] = "0" * 64
    outbox.write_text(json.dumps(data))
    with pytest.raises(ContractError):
        _broadcast(case, outbox=outbox)
    assert first["status"] == "broadcast"
    assert core.wallet_sign_calls == 1


def test_expired_grant_still_cannot_start_a_new_signing_attempt(tmp_path, monkeypatch):
    # Keep the operator approval valid while the grant itself has expired.
    start = utc_now() - timedelta(minutes=3)
    registry, keys, bundle, psbt, unsigned = make_bundle(now=start, grant_seconds=120)
    witness, config = create_durable_state(tmp_path, registry)
    core = FakeCore(bundle["intent"], unsigned, psbt)
    monkeypatch.setattr(workflow, "make_rpc", lambda *args, **kwargs: core)
    psbt_path = tmp_path / "prepared.psbt"
    psbt_path.write_bytes(psbt)
    with pytest.raises(ContractError) as exc:
        workflow.sign_psbt(
            config, bundle, psbt_path, keys["receipt"], registry,
            explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness,
        )
    assert exc.value.code == "GRANT_EXPIRED"
    assert core.wallet_sign_calls == 0


def test_read_only_witness_probe_never_creates_a_missing_database(tmp_path):
    missing = tmp_path / "absent-witness.sqlite3"
    with pytest.raises(ContractError) as exc:
        read_checkpoint_readonly(missing)
    assert exc.value.code == "WITNESS_DATABASE_MISSING"
    assert not missing.exists()
