from pathlib import Path
import tempfile
import threading
import time
from urllib.error import URLError

import pytest

from services.btc_node_agent import (
    LocalBitcoinNodeAgent,
    NodeAgentError,
    _https_adapter_url,
    _loopback_rpc_url,
)
from services.btc_deposit_outbox import BtcDepositOutboxError

TXID = "11" * 32
BLOCK = "aa" * 32
GENESIS = "00" * 31 + "01"
WATCH = "bc1qwatchaddress000000000000000000000000000"


class FakeRpc:
    def __init__(self):
        self.height = 976278
        self.block_hash = BLOCK
        self.mempool = []
        self.decoded = {
            "txid": TXID,
            "vout": [
                {"n": 0, "value": "0.00100000", "scriptPubKey": {"address": WATCH}},
            ],
        }
        self.blocks = {
            self.height: {
                "hash": self.block_hash,
                "height": self.height,
                "tx": [dict(self.decoded)],
            }
        }
        self.zmq_notifications = [
            {"type": "pubhashblock", "address": "tcp://127.0.0.1:28332"},
            {"type": "pubrawtx", "address": "tcp://127.0.0.1:28333"},
            {"type": "pubsequence", "address": "tcp://127.0.0.1:28334"},
        ]

    def call(self, method, params):
        if method == "getblockchaininfo":
            return {
                "chain": "main",
                "blocks": self.height,
                "headers": self.height,
                "initialblockdownload": False,
                "pruned": True,
                "pruneheight": getattr(self, "prune_height", 0),
            }
        if method == "getblockcount":
            return self.height
        if method == "getblockhash":
            height = params[0]
            if height == 0:
                return GENESIS
            if height == self.height:
                return self.block_hash
            return f"{height:064x}"[-64:]
        if method == "decoderawtransaction":
            return dict(self.decoded)
        if method == "getrawtransaction":
            return dict(self.decoded)
        if method == "getrawmempool":
            return list(self.mempool)
        if method == "getblock":
            block_hash = params[0]
            if block_hash == self.block_hash:
                return dict(self.blocks[self.height])
            height = int(block_hash, 16)
            return {
                "hash": block_hash,
                "height": height,
                "tx": [],
            }
        if method == "getzmqnotifications":
            return list(self.zmq_notifications)
        if method == "validateaddress":
            return {"isvalid": params[0] == WATCH}
        raise AssertionError((method, params))


class LargeMempoolRpc(FakeRpc):
    def __init__(self, total=100_000):
        super().__init__()
        self.mempool = [f"{index:064x}" for index in range(1, total + 1)]
        self.active_lookups = 0
        self.max_active_lookups = 0
        self._lookup_lock = threading.Lock()

    def call(self, method, params):
        if method == "getrawtransaction":
            with self._lookup_lock:
                self.active_lookups += 1
                self.max_active_lookups = max(self.max_active_lookups, self.active_lookups)
            try:
                # Make overlap observable while keeping the test bounded.
                time.sleep(0.0001)
                return {"txid": params[0], "vout": []}
            finally:
                with self._lookup_lock:
                    self.active_lookups -= 1
        return super().call(method, params)


class WatchWalletRpc(FakeRpc):
    def __init__(self, *, descriptor_timestamp=1794904638, entries=None):
        super().__init__()
        self.descriptor_timestamp = descriptor_timestamp
        self.wallet_entries = list(entries or [])
        self.wallet_calls = []

    def wallet_call(self, wallet, method, params):
        self.wallet_calls.append((wallet, method, list(params)))
        if method == "getwalletinfo":
            return {
                "walletname": wallet,
                "scanning": False,
                "txcount": len(self.wallet_entries),
                "lastprocessedblock": {
                    "height": self.height,
                    "hash": self.block_hash,
                },
            }
        if method == "listdescriptors":
            return {
                "descriptors": [
                    {
                        "desc": "wpkh([test/84h/0h/0h]xpub/0/*)#checksum",
                        "timestamp": self.descriptor_timestamp,
                        "active": True,
                        "internal": False,
                    },
                    {
                        "desc": "wpkh([test/84h/0h/0h]xpub/1/*)#checksum",
                        "timestamp": self.descriptor_timestamp,
                        "active": True,
                        "internal": True,
                    },
                ]
            }
        if method == "getaddressinfo":
            return {"ismine": params[0] == WATCH}
        if method == "listtransactions":
            _account, count, skip, _include_watchonly = params
            return self.wallet_entries[skip:skip + count]
        if method == "gettransaction":
            txid = params[0]
            return {
                "txid": txid,
                "confirmations": 1,
                "walletconflicts": [],
                "decoded": dict(self.decoded),
            }
        raise AssertionError((method, params))


class FakeAdapter:
    def __init__(self):
        self.pushes = []
        self.deposits = []
        self.statuses = []

    def push_tip(self, *, height, block_hash, sequence, status=None):
        self.pushes.append((height, block_hash, sequence))
        self.statuses.append(dict(status or {}))

    def push_deposit(self, payload):
        self.deposits.append(dict(payload))
        return "accepted"


@pytest.fixture()
def agent():
    with tempfile.TemporaryDirectory() as td:
        rpc = FakeRpc()
        adapter = FakeAdapter()
        instance = LocalBitcoinNodeAgent(
            db_path=str(Path(td) / "observer.db"),
            watch_registry={WATCH: "bridge-intent-1"},
            rpc=rpc,
            adapter=adapter,
            minimum_confirmations=3,
        )
        yield instance, rpc, adapter


def test_preflight_accepts_synced_pruned_mainnet(agent):
    instance, _rpc, _adapter = agent
    assert instance.preflight() == {
        "chain": "main",
        "genesis_hash": GENESIS,
        "blocks": 976278,
        "pruned": True,
        "prune_height": 0,
        "synced": True,
    }
    assert instance.outbox is not None


def test_publish_tip_uses_durable_monotonic_sequence(agent):
    instance, _rpc, adapter = agent
    assert instance.publish_tip() == (976278, BLOCK, 1)
    assert instance.publish_tip() == (976278, BLOCK, 2)
    assert adapter.pushes == [
        (976278, BLOCK, 1),
        (976278, BLOCK, 2),
    ]


def test_rawtx_is_observed_without_txindex(agent):
    instance, _rpc, _adapter = agent
    assert instance.handle_rawtx(b"\x01\x02") == 1
    rows = instance.store.by_txid(TXID)
    assert len(rows) == 1
    assert rows[0].amount_sats == 100000
    assert rows[0].confirmations == 0


def test_new_block_reconciles_and_pushes_tip(agent):
    instance, _rpc, adapter = agent
    instance.handle_rawtx(b"\x01")
    matched, height, block_hash, sequence = instance.handle_new_block()
    assert matched == 1
    assert height == 976278
    assert block_hash == BLOCK
    assert sequence == 1
    row = instance.store.by_txid(TXID)[0]
    assert row.block_height == 976278
    assert row.confirmations == 1
    assert adapter.pushes[-1] == (976278, BLOCK, 1)


def test_remote_rpc_url_is_rejected():
    with pytest.raises(NodeAgentError, match="loopback"):
        _loopback_rpc_url("http://192.168.1.10:8332")


def test_public_adapter_requires_https():
    with pytest.raises(NodeAgentError, match="https"):
        _https_adapter_url("http://btc-api.thronoschain.org")


def test_sequence_remove_marks_seen_event_dropped(agent):
    instance, _rpc, _adapter = agent
    instance.handle_rawtx(b"\x01")
    body = bytes.fromhex(TXID) + b"R" + (77).to_bytes(8, "little")
    event = instance.handle_sequence(body)
    assert event["label"] == "R"
    row = instance.store.by_txid(TXID)[0]
    assert row.state == "dropped"


def test_sequence_add_recovers_watched_mempool_tx(agent):
    instance, _rpc, _adapter = agent
    body = bytes.fromhex(TXID) + b"A" + (78).to_bytes(8, "little")
    event = instance.handle_sequence(body)
    assert event["label"] == "A"
    assert event["changed"] == 1
    row = instance.store.by_txid(TXID)[0]
    assert row.state == "seen"


def test_zmq_message_sequence_gap_is_detected(agent):
    instance, _rpc, _adapter = agent
    assert instance._check_zmq_message_sequence(b"rawtx", (10).to_bytes(4, "little")) is False
    assert instance._check_zmq_message_sequence(b"rawtx", (11).to_bytes(4, "little")) is False
    assert instance._check_zmq_message_sequence(b"rawtx", (13).to_bytes(4, "little")) is True


def test_recover_from_checkpoint_backfills_missed_blocks(agent):
    instance, rpc, _adapter = agent
    old_height = rpc.height - 2
    old_hash = f"{old_height:064x}"[-64:]
    instance.store.save_checkpoint(old_height, old_hash, observed_at=1)

    blocks, matches = instance.recover_from_checkpoint()
    assert blocks == 2
    assert matches == 1


def test_recover_from_checkpoint_fails_closed_on_large_gap(agent, monkeypatch):
    instance, rpc, _adapter = agent
    old_height = rpc.height - 3
    old_hash = f"{old_height:064x}"[-64:]
    instance.store.save_checkpoint(old_height, old_hash, observed_at=1)
    monkeypatch.setenv("BTC_BACKFILL_MAX_BLOCKS", "2")

    with pytest.raises(NodeAgentError, match="gap_exceeds_backfill_limit"):
        instance.recover_from_checkpoint()
    assert instance.store.get_meta_int("observer_reconciliation_required") == 1


def test_sequence_rejects_invalid_body(agent):
    instance, _rpc, _adapter = agent
    with pytest.raises(NodeAgentError, match="invalid_zmq_sequence_body"):
        instance.handle_sequence(b"bad")



def test_preflight_rejects_wrong_network_watch_address():
    with tempfile.TemporaryDirectory() as td:
        rpc = FakeRpc()
        instance = LocalBitcoinNodeAgent(
            db_path=str(Path(td) / "observer.db"),
            watch_registry={"tb1qwrongnetwork000000000000000000000000000": "intent"},
            rpc=rpc,
            adapter=FakeAdapter(),
        )
        with pytest.raises(NodeAgentError, match="wrong_network_watch_address"):
            instance.preflight()


def test_heartbeat_does_not_advance_observer_checkpoint(agent):
    instance, rpc, _adapter = agent
    instance.preflight()
    old_height = rpc.height - 1
    old_hash = f"{old_height:064x}"[-64:]
    instance.store.save_checkpoint(old_height, old_hash, observed_at=1)

    height, block_hash, sequence = instance.publish_heartbeat()
    assert (height, block_hash, sequence) == (rpc.height, BLOCK, 1)
    checkpoint = instance.store.checkpoint()
    assert checkpoint["block_height"] == old_height
    assert checkpoint["block_hash"] == old_hash


def test_confirmed_outbox_delivery_acks_without_balance_credit(agent):
    instance, _rpc, adapter = agent
    instance.preflight()
    instance.delivery_enabled = True
    instance.store.upsert(
        txid=TXID,
        vout=0,
        address=WATCH,
        owner_ref="bridge-intent-1",
        amount_sats=100000,
        confirmations=3,
        block_hash=BLOCK,
        block_height=976278,
        minimum_confirmations=3,
        observed_at=1,
    )
    assert instance.enqueue_confirmed_deposits() == 1
    assert instance.deliver_outbox(limit=1) == 1
    assert len(adapter.deposits) == 1
    assert adapter.deposits[0]["idempotency_key"] == f"main:{TXID}:0"
    assert instance.outbox.counts() == {"acknowledged": 1}


def test_existing_reconciliation_flags_enter_degraded_mode_without_startup_crash(agent):
    instance, _rpc, adapter = agent
    instance.preflight()
    instance.store.set_meta_int("node_agent_sequence", 38698)
    instance.store.set_meta_int("zmq_gap_detected", 1)
    instance.store.set_meta_int("observer_reconciliation_required", 1)

    assert instance.recover_from_checkpoint() == (0, 0)
    assert instance.try_enqueue_confirmed_deposits() == 0
    assert instance.publish_heartbeat() == (976278, BLOCK, 38699)
    assert instance.store.checkpoint() is None
    assert adapter.statuses[-1]["mode"] == "degraded_reconciliation_required"
    assert adapter.statuses[-1]["reconciliation_required"] is True


def test_blocked_outbox_does_not_stop_heartbeat_or_block_observation(agent):
    instance, _rpc, adapter = agent
    instance.preflight()
    instance.store.set_meta_int("observer_reconciliation_required", 1)

    matched, height, block_hash, sequence = instance.handle_new_block()

    assert (matched, height, block_hash, sequence) == (1, 976278, BLOCK, 1)
    assert adapter.pushes[-1] == (976278, BLOCK, 1)
    assert adapter.statuses[-1]["mode"] == "degraded_reconciliation_required"
    assert instance.store.checkpoint() is None


def test_disabled_delivery_keeps_outbox_pending_and_never_credits(agent):
    instance, _rpc, adapter = agent
    instance.preflight()
    instance.store.upsert(
        txid=TXID,
        vout=0,
        address=WATCH,
        owner_ref="bridge-intent-1",
        amount_sats=100000,
        confirmations=3,
        block_hash=BLOCK,
        block_height=976278,
        minimum_confirmations=3,
        observed_at=1,
    )
    assert instance.try_enqueue_confirmed_deposits() == 1
    instance.delivery_enabled = False
    assert instance.deliver_outbox(limit=1) == 0
    assert instance.outbox.counts() == {"pending": 1}
    assert adapter.deposits == []


def test_blocked_outbox_keeps_heartbeat_alive_and_reports_degraded_mode(agent, monkeypatch):
    instance, _rpc, adapter = agent
    instance.preflight()

    def blocked_enqueue():
        raise BtcDepositOutboxError("temporary_outbox_lock")

    monkeypatch.setattr(instance, "enqueue_confirmed_deposits", blocked_enqueue)

    assert instance.try_enqueue_confirmed_deposits() == 0
    assert instance.store.get_meta_int("outbox_blocked") == 1
    assert instance.status_snapshot(tip=(976278, BLOCK))["mode"] == "degraded_outbox_blocked"
    assert instance.publish_heartbeat() == (976278, BLOCK, 1)
    assert adapter.statuses[-1]["mode"] == "degraded_outbox_blocked"


def test_startup_mempool_recovery_is_read_only(agent):
    instance, rpc, _adapter = agent
    rpc.mempool = [TXID]
    matches = instance.recover_startup_mempool()
    assert matches == 1
    assert instance.store.by_txid(TXID)[0].block_hash is None
    assert instance.store.by_txid(TXID)[0].state == "seen"


def test_restart_preserves_sequence_flags_and_checkpoint(agent):
    instance, rpc, adapter = agent
    instance.preflight()
    instance.publish_tip()
    db_path = instance.db_path
    instance.store.set_meta_int("zmq_gap_detected", 1)
    instance.store.set_meta_int("observer_reconciliation_required", 1)

    reopened = LocalBitcoinNodeAgent(
        db_path=db_path,
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=adapter,
        minimum_confirmations=3,
    )
    reopened.preflight()
    assert reopened.store.get_meta_int("node_agent_sequence") == 1
    assert reopened.reconciliation_required() is True
    assert reopened.store.checkpoint()["block_height"] == 976278


def test_pruned_node_refuses_recovery_below_retained_boundary(agent):
    instance, rpc, _adapter = agent
    rpc.prune_height = rpc.height - 1
    instance.preflight()
    old_height = rpc.height - 2
    instance.store.save_checkpoint(old_height, f"{old_height:064x}"[-64:], observed_at=1)

    with pytest.raises(NodeAgentError, match="below_prune_boundary"):
        instance.recover_from_checkpoint()
    assert instance.reconciliation_required() is True


def test_publish_tip_does_not_advance_checkpoint_when_reconciliation_is_required(agent):
    instance, rpc, _adapter = agent
    instance.preflight()
    old_height = rpc.height - 1
    old_hash = f"{old_height:064x}"[-64:]
    instance.store.save_checkpoint(old_height, old_hash, observed_at=1)
    instance.store.set_meta_int("observer_reconciliation_required", 1)

    instance.publish_tip()

    assert instance.store.checkpoint()["block_height"] == old_height


def test_adapter_retries_transient_https_without_allocating_new_sequence(monkeypatch):
    from services.btc_node_agent import AdapterClient

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return b'{"accepted":true,"credit_applied":false,"status":"accepted"}'

    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, request.data, timeout))
        if len(calls) < 3:
            raise URLError("temporary timeout")
        return Response()

    monkeypatch.setenv("BTC_ADAPTER_NODE_AGENT_TOKEN", "test-token")
    monkeypatch.setenv("BTC_ADAPTER_MAX_RETRIES", "2")
    monkeypatch.setenv("BTC_ADAPTER_RETRY_BACKOFF_SECONDS", "0")
    monkeypatch.setattr("services.btc_node_agent.urlopen", fake_urlopen)

    client = AdapterClient()
    client.push_tip(height=976278, block_hash=BLOCK, sequence=38699)

    assert len(calls) == 3
    assert calls[0][1] == calls[1][1] == calls[2][1]


def test_large_mempool_recovery_is_bounded_and_durable(tmp_path):
    rpc = LargeMempoolRpc()
    instance = LocalBitcoinNodeAgent(
        db_path=str(tmp_path / "observer.db"),
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=FakeAdapter(),
        minimum_confirmations=3,
    )
    instance.mempool_batch_size = 250
    instance.mempool_rpc_concurrency = 4
    assert instance.recover_startup_mempool() == 0
    progress = instance.store.recovery_progress()
    assert progress["kind"] == "mempool"
    assert progress["snapshot_total"] == 100_000
    assert progress["processed"] == 100_000
    assert progress["coverage_complete"] == 1
    assert rpc.max_active_lookups <= 4
    assert instance.reconciliation_required() is False


def test_mempool_progress_resumes_from_durable_cursor(tmp_path, monkeypatch):
    rpc = LargeMempoolRpc(total=10)
    instance = LocalBitcoinNodeAgent(
        db_path=str(tmp_path / "observer.db"),
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=FakeAdapter(),
        minimum_confirmations=3,
    )
    instance.mempool_batch_size = 5
    instance.mempool_rpc_concurrency = 2
    original = instance.store.save_recovery_progress
    stopped = {"value": False}

    def stop_after_first_batch(**values):
        original(**values)
        if values.get("kind") == "mempool" and values.get("processed") == 5 and not stopped["value"]:
            stopped["value"] = True
            raise RuntimeError("simulated restart")

    monkeypatch.setattr(instance.store, "save_recovery_progress", stop_after_first_batch)
    with pytest.raises(RuntimeError, match="simulated restart"):
        instance.recover_startup_mempool()
    assert instance.store.recovery_progress()["cursor"] == 5

    reopened = LocalBitcoinNodeAgent(
        db_path=str(tmp_path / "observer.db"),
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=FakeAdapter(),
        minimum_confirmations=3,
    )
    reopened.mempool_batch_size = 5
    reopened.mempool_rpc_concurrency = 2
    assert reopened.recover_startup_mempool() == 0
    assert reopened.store.recovery_progress()["processed"] == 10
    assert reopened.store.recovery_progress()["coverage_complete"] == 1


def test_watch_wallet_timestamp_now_is_not_historical_authority(tmp_path, monkeypatch):
    monkeypatch.setenv("BTC_WATCH_WALLET", "ThronosBridgeWatch")
    rpc = WatchWalletRpc()
    instance = LocalBitcoinNodeAgent(
        db_path=str(tmp_path / "observer.db"),
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=FakeAdapter(),
        minimum_confirmations=3,
    )
    result = instance.reconcile_watch_wallet()
    assert result["wallet_synced"] is True
    assert result["watched_addresses_verified"] is True
    assert result["mempool_coverage_complete"] is True
    assert result["historical_coverage_complete"] is False
    assert result["coverage_complete"] is False
    progress = instance.store.recovery_progress()
    assert progress["phase"] == "wallet_current_coverage"
    assert instance.reconciliation_required() is False


def test_watch_wallet_pagination_conflicts_spent_outputs_and_reorgs_are_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("BTC_WATCH_WALLET", "ThronosBridgeWatch")
    receive = {
        "txid": TXID,
        "category": "receive",
        "address": WATCH,
        "vout": 0,
        "amount": "0.00100000",
        "confirmations": 1,
        "blockhash": BLOCK,
        "blockheight": 976278,
        "walletconflicts": [],
    }
    conflicted = {
        "txid": "22" * 32,
        "category": "conflicted",
        "confirmations": -1,
        "walletconflicts": ["33" * 32],
    }
    spent = {
        "txid": "44" * 32,
        "category": "send",
        "vout": 1,
        "confirmations": 2,
        "walletconflicts": [],
    }
    rpc = WatchWalletRpc(entries=[receive, conflicted, spent])
    instance = LocalBitcoinNodeAgent(
        db_path=str(tmp_path / "observer.db"),
        watch_registry={WATCH: "bridge-intent-1"},
        rpc=rpc,
        adapter=FakeAdapter(),
        minimum_confirmations=3,
    )
    result = instance.reconcile_watch_wallet()
    assert result["conflicts"] == 1
    assert result["spent_outputs"] == 1
    assert result["reorgs"] == 0
    assert any(call[1] == "listtransactions" and call[2][2] == 0 for call in rpc.wallet_calls)
    assert instance.store.by_txid(TXID)[0].confirmations == 1
    assert instance.reconciliation_required() is False
