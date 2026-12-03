"""P0-A regression coverage for canonical BTC pledge crediting."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import btc_pledge_watcher as watcher
from services.btc_pledge_credit import (
    BtcPledgeCreditStore,
    CreditBoundaryError,
    CreditConflict,
    MAINNET_GENESIS_HASH,
)


TXID = "11" * 32
GENESIS = MAINNET_GENESIS_HASH


def request(**overrides):
    value = {
        "network": "mainnet",
        "genesis_hash": GENESIS,
        "btc_txid": TXID,
        "vout": 0,
        "deposit_purpose": "pledge",
        "btc_amount": "0.00200000",
        "btc_amount_sats": 200000,
        "btc_address": "bc1qsource",
        "thr_address": "THRRECIPIENT",
        "thr_amount": "66.666660",
        "thr_amount_micro": 66666660,
    }
    value.update(overrides)
    return value


@pytest.fixture()
def store(tmp_path):
    return BtcPledgeCreditStore(str(tmp_path / "ledger.sqlite3"))


def test_first_credit_and_identical_retry_are_atomic_and_idempotent(store):
    first = store.credit(request())
    replay = store.credit(request())

    assert first.status == "credited"
    assert first.idempotent_replay is False
    assert replay.status == "replayed"
    assert replay.idempotent_replay is True
    assert replay.event_id == first.event_id
    assert store.balance("THRRECIPIENT") == pytest.approx(66.66666)


@pytest.mark.parametrize("field", ["thr_address", "btc_amount", "thr_amount", "deposit_purpose"])
def test_conflicting_terms_for_existing_outpoint_are_rejected(store, field):
    store.credit(request())
    changed = request()
    if field == "thr_address":
        changed["thr_address"] = "THROTHER"
    elif field == "btc_amount":
        changed["btc_amount"] = "0.00300000"
        changed["btc_amount_sats"] = 300000
    elif field == "thr_amount":
        changed["thr_amount"] = "99.999990"
        changed["thr_amount_micro"] = 99999990
    else:
        changed["deposit_purpose"] = "bridge"
    with pytest.raises(CreditConflict, match="conflicting_btc_pledge_outpoint"):
        store.credit(changed)


def test_same_txid_different_vouts_are_distinct_deposits(store):
    first = store.credit(request(vout=0))
    second = store.credit(request(vout=1, btc_amount="0.00100000", btc_amount_sats=100000, thr_amount="33.333330", thr_amount_micro=33333330))

    assert first.event_id != second.event_id
    assert first.outpoint == f"{TXID}:0"
    assert second.outpoint == f"{TXID}:1"
    assert store.balance("THRRECIPIENT") == pytest.approx(99.99999)


def test_concurrent_duplicate_requests_increment_once(store):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _index: store.credit(request()), range(8)))

    assert sum(result.status == "credited" for result in results) == 1
    assert sum(result.status == "replayed" for result in results) == 7
    assert store.balance("THRRECIPIENT") == pytest.approx(66.66666)


def test_crash_before_commit_rolls_back_event_and_balance(tmp_path):
    failing = BtcPledgeCreditStore(
        str(tmp_path / "ledger.sqlite3"),
        before_commit_hook=lambda: (_ for _ in ()).throw(RuntimeError("simulated crash")),
    )
    with pytest.raises(RuntimeError, match="simulated crash"):
        failing.credit(request())
    retry = BtcPledgeCreditStore(str(tmp_path / "ledger.sqlite3"))
    assert retry.balance("THRRECIPIENT") == 0
    assert retry.credit(request()).status == "credited"


def test_crash_after_commit_is_a_lost_response_and_retry_is_replay(tmp_path):
    lost_response = BtcPledgeCreditStore(
        str(tmp_path / "ledger.sqlite3"),
        after_commit_hook=lambda: (_ for _ in ()).throw(RuntimeError("response lost")),
    )
    with pytest.raises(RuntimeError, match="response lost"):
        lost_response.credit(request())
    retry = BtcPledgeCreditStore(str(tmp_path / "ledger.sqlite3"))
    assert retry.credit(request()).status == "replayed"
    assert retry.balance("THRRECIPIENT") == pytest.approx(66.66666)


def test_canonical_identity_rejects_missing_or_invalid_outpoint(store):
    with pytest.raises(CreditBoundaryError, match="canonical_outpoint_required"):
        store.credit(request(vout=None))
    with pytest.raises(CreditBoundaryError, match="invalid_btc_txid"):
        store.credit(request(btc_txid="placeholder"))


def test_watcher_accepts_201_and_200_replay_contract():
    responses = [Mock(status_code=201, text="", json=lambda: {"ok": True}), Mock(status_code=200, text="", json=lambda: {"ok": True})]
    with patch.object(watcher.requests, "post", side_effect=responses) as post:
        assert watcher.call_master_node_api("/api/btc/pledge", {"btc_txid": TXID}) == {"ok": True}
        assert watcher.call_master_node_api("/api/btc/pledge", {"btc_txid": TXID}) == {"ok": True}
    assert post.call_count == 2


def test_watcher_rejects_uncontracted_success_status():
    response = Mock(status_code=202, text="accepted", json=lambda: {"ok": True})
    with patch.object(watcher.requests, "post", return_value=response):
        assert watcher.call_master_node_api("/api/btc/pledge", {"btc_txid": TXID}) is None


def test_watcher_preserves_two_vouts_and_does_not_collapse_txid():
    raw = {
        "txid": TXID,
        "status": {"confirmed": True, "block_time": 1},
        "vin": [],
        "vout": [
            {"n": 0, "value": 100000, "scriptpubkey_address": "vault"},
            {"n": 1, "value": 200000, "scriptpubkey_address": "vault"},
        ],
    }
    response = Mock(json=lambda: [raw], raise_for_status=lambda: None)
    with patch.object(watcher.requests, "get", return_value=response), patch.object(watcher, "load_user_registry", return_value={}):
        rows = watcher._fetch_vault_txs_adapter("vault")
    assert [row["vout"] for row in rows] == [0, 1]


def test_watcher_restart_retries_the_same_canonical_outpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, "PROCESSED_TXS_FILE", str(tmp_path / "processed.json"))
    monkeypatch.setattr(watcher, "UNRESOLVED_TXS_FILE", str(tmp_path / "unresolved.json"))
    monkeypatch.setattr(watcher, "USER_REGISTRY_FILE", str(tmp_path / "registry.json"))
    monkeypatch.setattr(watcher, "PLEDGE_CHAIN_FILE", str(tmp_path / "pledges.json"))
    Path(watcher.PROCESSED_TXS_FILE).write_text("[]", encoding="utf-8")
    tx = {
        "txid": TXID,
        "vout": 3,
        "address": "bc1qsource",
        "amount": 0.002,
        "confirmations": 2,
    }
    user = {"thr_address": "THRRECIPIENT", "btc_address": "bc1qsource"}
    with patch.object(watcher, "sync_pledge_chain_from_fallback"), patch.object(watcher, "get_vault_transactions", side_effect=[[tx], []]), patch.object(watcher, "resolve_user_from_tx", return_value=None), patch.object(watcher, "create_pledge_transaction", return_value=False):
        watcher.watch_btc_pledges()
    with patch.object(watcher, "sync_pledge_chain_from_fallback"), patch.object(watcher, "get_vault_transactions", return_value=[]), patch.object(watcher, "resolve_user_from_tx", return_value=user), patch.object(watcher, "create_pledge_transaction", return_value=True) as create:
        watcher.watch_btc_pledges()
    assert f"{TXID}:3" in json.loads(Path(watcher.PROCESSED_TXS_FILE).read_text(encoding="utf-8"))
    create.assert_called_once()
    assert create.call_args.kwargs["vout"] == 3


def test_watcher_is_read_only_when_canonical_observer_delivery_is_enabled(monkeypatch):
    monkeypatch.setattr(watcher, "BTC_PLEDGE_CANONICAL_OBSERVER_ENABLED", True)
    with patch.object(watcher, "get_vault_transactions") as get_txs:
        watcher.watch_btc_pledges()
    get_txs.assert_not_called()


def test_historical_audit_is_read_only_and_reports_legacy_duplicates(tmp_path):
    chain = tmp_path / "phantom_tx_chain.json"
    chain.write_text(
        json.dumps(
            [
                {"type": "btc_pledge", "btc_txid": TXID, "thr_address": "A"},
                {"type": "btc_pledge", "btc_txid": TXID, "thr_address": "B"},
            ]
        ),
        encoding="utf-8",
    )
    before = chain.read_bytes()
    result = subprocess.run(
        [sys.executable, "tools/audit_btc_pledge_duplicates.py", "--chain", str(chain), "--sqlite", str(tmp_path / "missing.db"), "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(result.stdout)
    assert report["chain"]["automatic_reversals"] == 0
    assert len(report["chain"]["legacy_records_requiring_review"]) == 2
    assert chain.read_bytes() == before


def test_server_route_returns_201_then_200_without_double_credit(tmp_path, monkeypatch):
    monkeypatch.delenv("MUSIC_VOLUME", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "server-data"))
    monkeypatch.setenv("EDU_DB_PATH", str(tmp_path / "server-data" / "l2e_edu.db"))
    import server

    db_path = str(tmp_path / "ledger.sqlite3")
    chain_path = str(tmp_path / "phantom_tx_chain.json")
    last_block_path = str(tmp_path / "last_block.json")
    monkeypatch.setenv("BTC_PLEDGE_CANONICAL_CREDIT_ENABLED", "1")
    monkeypatch.setattr(server, "LEDGER_DB_FILE", db_path)
    monkeypatch.setattr(server, "USE_SQLITE_LEDGER", True)
    monkeypatch.setattr(server, "CHAIN_FILE", chain_path)
    monkeypatch.setattr(server, "LAST_BLOCK_FILE", last_block_path)
    monkeypatch.setattr(server, "broadcast_tx", lambda _tx: None)
    monkeypatch.setattr(server, "update_last_block", lambda *_args, **_kwargs: None)

    payload = request(secret=server.ADMIN_SECRET)
    first = server.app.test_client().post("/api/btc/pledge", json=payload)
    second = server.app.test_client().post("/api/btc/pledge", json=payload)
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.get_json()["event_id"] == second.get_json()["event_id"]
    assert BtcPledgeCreditStore(db_path).balance("THRRECIPIENT") == pytest.approx(66.66666)


def test_server_route_is_fail_closed_when_feature_flag_is_off(tmp_path, monkeypatch):
    monkeypatch.delenv("MUSIC_VOLUME", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "server-data"))
    monkeypatch.setenv("EDU_DB_PATH", str(tmp_path / "server-data" / "l2e_edu.db"))
    import server

    monkeypatch.setenv("BTC_PLEDGE_CANONICAL_CREDIT_ENABLED", "0")
    payload = request(secret=server.ADMIN_SECRET)
    response = server.app.test_client().post("/api/btc/pledge", json=payload)
    assert response.status_code == 503
    assert response.get_json()["error"] == "btc_pledge_canonical_credit_disabled"
