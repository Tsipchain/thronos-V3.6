from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest
from jsonschema import Draft202012Validator, validate
from referencing import Registry as SchemaRegistry, Resource

from thronos_regtest_settlement import bootstrap, workflow
from thronos_regtest_settlement.journal import DurableJournal
from thronos_regtest_settlement.recovery import inspect_recovery_state
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.security import ContractError, canonical_json, utc_now
from thronos_regtest_settlement.protocol import FRESH_APPROVAL_DOMAIN, FRESH_GRANT_DOMAIN
from thronos_regtest_settlement.security import DOMAINS, verify_object
from thronos_regtest_settlement.witness import SQLiteWitness
from thronos_regtest_settlement import bitcoin
from thronos_regtest_settlement.bitcoin import SIGNER_METHODS
from test_regtest_settlement_v0548 import FakeCore, make_bundle

PREFLIGHT = {"state": "verified_never_initialized", "candidate_for_fresh_genesis": True,
             "open_reservations": 0, "witness_state": "uninitialized"}


def _registry(monkeypatch):
    now = utc_now()
    registry, keys, old_bundle, psbt, unsigned = make_bundle(now=now)
    registry["profile"] = "thronos-regtest-public-key-registry-v0.5.5.0"
    digest = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest()
    monkeypatch.setattr(bootstrap, "PINNED_V0550_REGISTRY_SHA256", digest)
    monkeypatch.setattr(bootstrap, "assert_registry_role_pins", lambda *_args, **_kwargs: None)
    return registry, keys, old_bundle, psbt, unsigned


def _authorization(registry, keys, *, now=None, preflight=PREFLIGHT, **kwargs):
    now = now or utc_now()
    return bootstrap.create_fresh_genesis_authorization(registry, keys["operator"], keys["authority"],
        now=now, expires_at=now + timedelta(hours=1), debian_preflight=preflight, **kwargs)


def _fresh_bundle(registry, keys, old_bundle):
    intent = old_bundle["intent"]
    approval = workflow.create_operator_approval(intent, keys["operator"],
        next(row for row in registry["keys"] if row["role"] == "operator"),
        expires_seconds=900, authority_domain_id=bootstrap.FRESH_AUTHORITY_ID,
        registry_sha256=registry_sha256(registry))
    return workflow.issue_authority_bundle(intent, approval, keys["authority"],
        next(row for row in registry["keys"] if row["role"] == "authority"), registry,
        authority_domain_id=bootstrap.FRESH_AUTHORITY_ID)


def _initialize(tmp_path, registry, keys, authorization):
    witness = SQLiteWitness(tmp_path / "witness.sqlite3")
    checkpoint = witness.initialize_fresh_genesis(authorization, registry, now=utc_now())
    assert checkpoint["authority_id"] == bootstrap.FRESH_AUTHORITY_ID
    journal = DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, bootstrap=True,
        registry=registry, bootstrap_authorization=authorization)
    return witness, journal


def _config(tmp_path):
    return {"authority_id": bootstrap.FRESH_AUTHORITY_ID, "epoch": 1,
        "single_executor_id": "synthetic-debian-executor", "fence_token": 1,
        "journal_file": str(tmp_path / "journal.sqlite3"),
        "signed_transaction_dir": str(tmp_path / "signed"),
        "bitcoin_rpc_url": "http://127.0.0.1:18443", "bitcoin_cookie_file": str(tmp_path / "cookie"),
        "bitcoin_wallet": "thronos-regtest-singer"}


def test_fresh_genesis_full_synthetic_settlement_flow(tmp_path, monkeypatch):
    registry, keys, old_bundle, psbt, unsigned = _registry(monkeypatch)
    authorization = _authorization(registry, keys)
    validate(authorization, json.loads((__import__("pathlib").Path(__file__).resolve().parents[1] /
        "docs/schemas/thronos-regtest-fresh-genesis-authorization-v0.5.5.0.json").read_text()))
    witness, journal = _initialize(tmp_path, registry, keys, authorization)
    config = _config(tmp_path)
    old_bundle["intent"]["destination_address"] = "bcrt1" + "q" * 30
    old_bundle["intent"]["change_address"] = "bcrt1" + "p" * 30
    bundle = _fresh_bundle(registry, keys, old_bundle)
    schema_dir = __import__("pathlib").Path(__file__).resolve().parents[1] / "docs/schemas"
    bundle_schema = json.loads((schema_dir / "thronos-regtest-fresh-settlement-bundle-v0.5.5.0.json").read_text())
    intent_schema = json.loads((schema_dir / "thronos-regtest-settlement-intent-v0.5.4.8.json").read_text())
    schema_registry = SchemaRegistry().with_resource(intent_schema["$id"], Resource.from_contents(intent_schema))
    Draft202012Validator(bundle_schema, registry=schema_registry).validate(bundle)
    historical_bundle = make_bundle(registry=registry, keys=keys, now=utc_now())[2]
    with pytest.raises(ContractError, match="authority domain"):
        journal.reserve(historical_bundle, registry, now=utc_now(), executor_id="synthetic-debian-executor", fence=1, request_id="cross-domain")
    core = FakeCore(bundle["intent"], unsigned, psbt)
    monkeypatch.setattr(workflow, "make_rpc", lambda *a, **k: core)
    psbt_path = tmp_path / "prepared.psbt"; psbt_path.write_bytes(psbt)
    signed = workflow.sign_psbt(config, bundle, psbt_path, keys["receipt"], registry,
        explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
    assert signed["status"] == "signed"
    assert journal.assert_synchronized()["genesis_id"] == authorization["bootstrap_id"]
    journal.close()

    restarted = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    assert restarted.assert_synchronized()["registry_sha256"] == authorization["registry_sha256"]
    restarted.close()

    receipt = signed["receipt"]
    outbox = tmp_path / "windows-outbox.json"
    broadcast = workflow.broadcast_transaction(config, bundle, receipt, core.signed_raw,
        keys["authority"], registry,
        explicit_confirmation=f"BROADCAST REGTEST {bundle['intent']['unsigned_txid']}",
        witness_checkpoint=witness.read(), outbox_path=outbox)
    assert broadcast["status"] == "broadcast" and core.sent
    assert workflow.import_events(config, outbox, registry, witness)[0]["event_state"] == "broadcast"
    reconciled = workflow.reconcile_transaction(config, bundle, receipt, core.signed_raw,
        keys["authority"], registry, outbox_path=outbox)
    assert reconciled["status"] == "confirmed" and reconciled["confirmations"] == 6
    replay = workflow.reconcile_transaction(config, bundle, receipt, core.signed_raw,
        keys["authority"], registry, outbox_path=outbox)
    assert replay["replayed"] is True
    assert [row["event_state"] for row in workflow.import_events(config, outbox, registry, witness)] == ["broadcast", "confirmed"]
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    assert journal.get_reservation(bundle["intent"]["authorization_ref"])["status"] == "confirmed"
    assert journal.assert_synchronized()["genesis_profile"] == bootstrap.FRESH_GENESIS_PROFILE
    journal.close(); witness.db.close()


def test_fresh_operator_and_authority_signatures_are_domain_separated(monkeypatch):
    registry, keys, old_bundle, *_ = _registry(monkeypatch)
    bundle = _fresh_bundle(registry, keys, old_bundle)
    approval, grant = bundle["operator_approval"], bundle["grant"]
    operator = next(row for row in registry["keys"] if row["role"] == "operator")
    authority = next(row for row in registry["keys"] if row["role"] == "authority")
    approval_fields = {key: value for key, value in approval.items() if key not in {"approval_hash", "signature"}}
    grant_fields = {key: value for key, value in grant.items() if key not in {"grant_hash", "signature"}}
    verify_object(operator["public_key"], FRESH_APPROVAL_DOMAIN, approval_fields,
                  approval["approval_hash"], approval["signature"])
    verify_object(authority["public_key"], FRESH_GRANT_DOMAIN, grant_fields,
                  grant["grant_hash"], grant["signature"])
    with pytest.raises(ContractError):
        verify_object(operator["public_key"], DOMAINS["approval"], approval_fields,
                      approval["approval_hash"], approval["signature"])
    with pytest.raises(ContractError):
        verify_object(authority["public_key"], DOMAINS["grant"], grant_fields,
                      grant["grant_hash"], grant["signature"])


def test_fresh_signer_recovery_uses_existing_wallet_identity(tmp_path, monkeypatch):
    registry, keys, old_bundle, psbt, unsigned = _registry(monkeypatch)
    authorization = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, authorization)
    config = _config(tmp_path)
    bundle = _fresh_bundle(registry, keys, old_bundle)
    intent = bundle["intent"]
    genesis_before = journal.assert_synchronized()
    assert genesis_before["authority_domain_id"] == bootstrap.FRESH_AUTHORITY_ID
    assert genesis_before["registry_sha256"] == authorization["registry_sha256"]
    journal.reserve(bundle, registry, now=utc_now(), executor_id=config["single_executor_id"],
        fence=config["fence_token"], request_id="wallet-identity-reserve")
    journal.claim_signing(intent["authorization_ref"], request_id="wallet-identity-sign-claim")
    journal.persist_signing_stage(intent["authorization_ref"], psbt)
    journal.close()

    core = FakeCore(intent, unsigned, psbt)
    routed_wallets = []
    def fake_make_rpc(_config, *, wallet, broadcast=False):
        routed_wallets.append((wallet, broadcast))
        return core
    monkeypatch.setattr(workflow, "make_rpc", fake_make_rpc)
    result = workflow.recover_signing(config, bundle, keys["receipt"], registry,
        explicit_confirmation=f"RECOVER SIGN REGTEST {intent['unsigned_txid']}", witness=witness)
    assert result["status"] == "recovered_without_resigning"
    assert routed_wallets == [("thronos-regtest-singer", False)]
    assert core.wallet_sign_calls == 0 and core.finalize_calls == 1
    reopened = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    final_checkpoint = reopened.assert_synchronized()
    assert final_checkpoint["genesis_id"] == authorization["bootstrap_id"]
    assert final_checkpoint["registry_sha256"] == authorization["registry_sha256"]
    assert reopened.get_reservation(intent["authorization_ref"])["status"] == "signed"
    reopened.close()
    witness.db.close()


def test_fresh_signer_rejects_wallet_substitution_before_rpc_or_journal(tmp_path, monkeypatch):
    registry, keys, old_bundle, psbt, _unsigned = _registry(monkeypatch)
    authorization = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, authorization)
    journal.close()
    config = _config(tmp_path)
    bundle = _fresh_bundle(registry, keys, old_bundle)
    psbt_path = tmp_path / "prepared.psbt"; psbt_path.write_bytes(psbt)
    def unexpected_rpc(*_args, **_kwargs):
        pytest.fail("wallet substitution reached the Bitcoin RPC adapter")
    monkeypatch.setattr(workflow, "make_rpc", unexpected_rpc)
    for substituted in ("thronos-regtest-signer", "untrusted-wallet"):
        wrong_config = {**config, "bitcoin_wallet": substituted}
        with pytest.raises(ContractError) as signing_error:
            workflow.sign_psbt(wrong_config, bundle, psbt_path, keys["receipt"], registry,
                explicit_confirmation=f"SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
        assert signing_error.value.code == "SIGNER_WALLET_FORBIDDEN"
        with pytest.raises(ContractError) as recovery_error:
            workflow.recover_signing(wrong_config, bundle, keys["receipt"], registry,
                explicit_confirmation=f"RECOVER SIGN REGTEST {bundle['intent']['unsigned_txid']}", witness=witness)
        assert recovery_error.value.code == "SIGNER_WALLET_FORBIDDEN"
    witness.db.close()


def test_wallet_alias_keeps_restricted_loopback_rpc_allowlist(tmp_path, monkeypatch):
    config = _config(tmp_path)
    cookie = tmp_path / "cookie"; cookie.write_text("synthetic:cookie", encoding="utf-8")
    requests = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _limit): return b'{"result":{"chain":"regtest"},"error":null}'
    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response()
    class FakeOpener:
        open = staticmethod(fake_urlopen)
    monkeypatch.setattr(bitcoin.urllib.request, "build_opener", lambda *_handlers: FakeOpener())
    rpc = workflow.make_rpc(config, wallet=workflow.validate_signer_wallet_identity(config))
    assert rpc.wallet == "thronos-regtest-singer"
    assert rpc.allowed_methods == SIGNER_METHODS
    assert rpc.call("getblockchaininfo")["chain"] == "regtest"
    assert requests[0][0].full_url.endswith("/wallet/thronos-regtest-singer")
    with pytest.raises(ContractError) as forbidden:
        rpc.call("sendrawtransaction", "00")
    assert forbidden.value.code == "RPC_METHOD_FORBIDDEN"


def test_fresh_genesis_rejects_bad_preflight_expiry_and_registry_substitution(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch)
    with pytest.raises(ContractError, match="Debian host"):
        _authorization(registry, keys, preflight={**PREFLIGHT, "open_reservations": 1})
    auth = _authorization(registry, keys)
    with pytest.raises(ContractError, match="not currently valid"):
        bootstrap.verify_fresh_genesis_authorization(auth, registry, now=utc_now() + timedelta(hours=2))
    mutated = json.loads(json.dumps(registry)); mutated["keys"][0]["identity"] += " substituted"
    with pytest.raises(ContractError, match="registry digest differs"):
        bootstrap.verify_fresh_genesis_authorization(auth, mutated, now=utc_now())


def test_witness_genesis_is_one_time_and_cannot_replay_or_replace_domain(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch)
    auth = _authorization(registry, keys)
    witness = SQLiteWitness(tmp_path / "witness.sqlite3")
    first = witness.initialize_fresh_genesis(auth, registry, now=utc_now())
    with pytest.raises(ContractError, match="cannot replace any initialized witness"):
        witness.initialize_fresh_genesis(auth, registry, now=utc_now())
    altered = dict(first); altered["registry_sha256"] = "sha256:" + "0" * 64
    altered_fields = {key: value for key, value in altered.items() if key != "checkpoint_hash"}
    from thronos_regtest_settlement.security import digest_object, JOURNAL_CHECKPOINT_DOMAIN
    altered["checkpoint_hash"] = digest_object(JOURNAL_CHECKPOINT_DOMAIN, altered_fields)
    with pytest.raises(ContractError, match="cannot change its authorized genesis"):
        witness.compare_and_set(first, altered)
    witness.db.close()


def test_historical_epoch1_cannot_be_relabelled_as_fresh_or_use_v0550_registry(tmp_path, monkeypatch):
    registry, keys, old_bundle, *_ = _registry(monkeypatch)
    auth = _authorization(registry, keys)
    witness = SQLiteWitness(tmp_path / "witness.sqlite3")
    # A legacy v0548 genesis retains its historical shape and has no fresh identity row.
    from thronos_regtest_settlement.witness import build_genesis
    historic_witness = SQLiteWitness(tmp_path / "historic-witness.sqlite3", genesis=build_genesis("thronos-earn-regtest-v0548"), initialize=True)
    journal = DurableJournal(tmp_path / "historic.sqlite3", tmp_path / "historic-signed", historic_witness,
        authority_id="thronos-earn-regtest-v0548", epoch=1, bootstrap=True)
    with pytest.raises(ContractError, match="durable authority epoch"):
        journal.reserve(old_bundle, registry, now=utc_now(), executor_id="synthetic-debian-executor", fence=1, request_id="cross-domain")
    journal.close(); historic_witness.db.close(); witness.db.close()
    with pytest.raises(ContractError, match="dual-signed approval"):
        DurableJournal(tmp_path / "no-auth.sqlite3", tmp_path / "no-auth-signed", SQLiteWitness(tmp_path / "empty.sqlite3"),
            authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, bootstrap=True, registry=registry)


def test_fresh_genesis_restart_and_local_anchor_rollback_are_distinguished(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch); auth = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, auth)
    result = inspect_recovery_state(tmp_path / "journal.sqlite3", tmp_path / "signed", witness)
    assert result["state"] == "initialized_synchronized"
    journal.close()
    anchor_path = tmp_path / "journal.sqlite3.anchor.json"
    anchor = json.loads(anchor_path.read_text())
    anchor["registry_sha256"] = "sha256:" + "f" * 64
    anchor_path.write_text(json.dumps(anchor))
    with pytest.raises(ContractError, match="journal and local durable anchor differ"):
        DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
            authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    witness.db.close()


def test_independent_witness_detects_fresh_journal_database_rollback(tmp_path, monkeypatch):
    registry, keys, old_bundle, *_ = _registry(monkeypatch); auth = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, auth)
    config = _config(tmp_path)
    bound = journal.checkpoint()
    snapshot = tmp_path / "pre-reservation.sqlite3"
    snapshot_db = __import__("sqlite3").connect(snapshot)
    journal.db.backup(snapshot_db); snapshot_db.close()
    anchor_snapshot = tmp_path / "pre-reservation.anchor.json"
    anchor_snapshot.write_bytes(__import__("pathlib").Path(str(config["journal_file"]) + ".anchor.json").read_bytes())
    bundle = _fresh_bundle(registry, keys, old_bundle)
    journal.reserve(bundle, registry, now=utc_now(), executor_id="synthetic-debian-executor",
        fence=1, request_id="fresh-rollback-probe")
    journal.close()
    __import__("shutil").copy2(snapshot, config["journal_file"])
    __import__("shutil").copy2(anchor_snapshot, str(config["journal_file"]) + ".anchor.json")
    rolled_back = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    assert rolled_back.checkpoint() == bound
    with pytest.raises(ContractError, match="journal and independent witness differ"):
        rolled_back.assert_synchronized()
    rolled_back.close(); witness.db.close()


def test_fresh_genesis_binding_recovers_exact_witness_commit_crash(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch); auth = _authorization(registry, keys)
    witness = SQLiteWitness(tmp_path / "witness.sqlite3")
    witness.initialize_fresh_genesis(auth, registry, now=utc_now())
    original_cas = witness.compare_and_set
    def commit_then_crash(expected, new_checkpoint):
        committed = original_cas(expected, new_checkpoint)
        raise RuntimeError("synthetic process exit after witness commit")
    monkeypatch.setattr(witness, "compare_and_set", commit_then_crash)
    with pytest.raises(RuntimeError, match="after witness commit"):
        DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
            authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, bootstrap=True,
            registry=registry, bootstrap_authorization=auth)
    monkeypatch.setattr(witness, "compare_and_set", original_cas)
    recovered = DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
        authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=registry)
    assert recovered.assert_synchronized()["status"] == "journal_bound"
    recovered.close(); witness.db.close()


def test_fresh_genesis_journal_bootstrap_replay_and_registry_replacement_fail(tmp_path, monkeypatch):
    registry, keys, *_ = _registry(monkeypatch); auth = _authorization(registry, keys)
    witness, journal = _initialize(tmp_path, registry, keys, auth)
    journal.close()
    with pytest.raises(ContractError, match="same offline genesis"):
        DurableJournal(tmp_path / "replay.sqlite3", tmp_path / "replay-signed", witness,
            authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, bootstrap=True,
            registry=registry, bootstrap_authorization=auth)
    altered = json.loads(json.dumps(registry)); altered["source_manifest_sha256"] += "-substitute"
    with pytest.raises(ContractError, match="registry digest differs"):
        DurableJournal(tmp_path / "journal.sqlite3", tmp_path / "signed", witness,
            authority_id=bootstrap.FRESH_AUTHORITY_ID, epoch=1, registry=altered)
    witness.db.close()
