"""Local Bitcoin Core node agent for the canonical Thronos BTC Observer.

Runs beside bitcoind. RPC and ZMQ remain loopback-only. The only network
egress is authenticated HTTPS to the public Thronos BTC adapter.

This process is read-only with respect to Bitcoin Core: no wallet unlock,
signing, private-key access, transaction creation, or broadcast RPC exists.
"""
from __future__ import annotations

import argparse
import base64
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import os
from pathlib import Path
import socket
import struct
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from services.btc_observer import BtcObserver, BtcObserverError, BtcObserverStore
from services.btc_deposit_outbox import BtcDepositOutbox, BtcDepositOutboxError

logger = logging.getLogger("btc_node_agent")

RPC_METHODS = frozenset(
    {
        "getblockchaininfo",
        "getblockcount",
        "getblockhash",
        "getblock",
        "getblockheader",
        "getbestblockhash",
        "decoderawtransaction",
        "getmempoolentry",
        "getrawtransaction",
        "getrawmempool",
        "getzmqnotifications",
        "validateaddress",
    }
)

WALLET_RPC_METHODS = frozenset(
    {
        "getaddressinfo",
        "gettransaction",
        "getwalletinfo",
        "listdescriptors",
        "listtransactions",
    }
)


class NodeAgentError(RuntimeError):
    pass


def _loopback_rpc_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "http":
        raise NodeAgentError("bitcoin_rpc_must_use_local_http")
    host = (parsed.hostname or "").lower()
    allowed = {"127.0.0.1", "::1", "localhost"}
    if host not in allowed:
        raise NodeAgentError("bitcoin_rpc_must_be_loopback")
    return value.rstrip("/")


def _https_adapter_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname:
        raise NodeAgentError("adapter_url_must_use_https")
    return value.rstrip("/")


def _default_cookie_file() -> Path | None:
    explicit = os.getenv("BITCOIN_RPC_COOKIE_FILE", "").strip()
    if explicit:
        return Path(explicit)

    # Bitcoin Core 28+ defaults to LOCALAPPDATA on Windows, but it keeps
    # using the legacy APPDATA/Roaming directory when that old directory
    # already exists. Check both for compatibility with upgraded nodes.
    roaming = os.getenv("APPDATA", "").strip()
    if roaming:
        candidate = Path(roaming) / "Bitcoin" / ".cookie"
        if candidate.exists():
            return candidate

    local = os.getenv("LOCALAPPDATA", "").strip()
    if local:
        candidate = Path(local) / "Bitcoin" / ".cookie"
        if candidate.exists():
            return candidate

    candidate = Path.home() / ".bitcoin" / ".cookie"
    return candidate if candidate.exists() else None


class BitcoinCoreRpc:
    def __init__(self) -> None:
        self.url = _loopback_rpc_url(
            os.getenv("BITCOIN_RPC_URL", "http://127.0.0.1:8332")
        )
        self.user = os.getenv("BITCOIN_RPC_USER", "")
        self.password = os.getenv("BITCOIN_RPC_PASSWORD", "")
        self.cookie_file = _default_cookie_file()
        self._counter = 0
        self._counter_lock = threading.Lock()

    def _credentials(self) -> str:
        if self.user or self.password:
            if not self.user or not self.password:
                raise NodeAgentError("incomplete_bitcoin_rpc_credentials")
            return f"{self.user}:{self.password}"
        if not self.cookie_file or not self.cookie_file.exists():
            raise NodeAgentError("bitcoin_rpc_cookie_not_found")
        value = self.cookie_file.read_text(encoding="utf-8").strip()
        if ":" not in value:
            raise NodeAgentError("invalid_bitcoin_rpc_cookie")
        return value

    def _call_url(self, url: str, method: str, params: list[Any]) -> Any:
        with self._counter_lock:
            self._counter += 1
            request_id = self._counter
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        ).encode("utf-8")
        auth = base64.b64encode(self._credentials().encode("utf-8")).decode("ascii")
        req = Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Basic {auth}",
            },
        )
        max_response = 64 * 1024 * 1024 if method == "getblock" else 16 * 1024 * 1024
        try:
            with urlopen(req, timeout=30 if method == "getblock" else 10) as response:
                raw = response.read(max_response + 1)
        except Exception as exc:
            raise NodeAgentError("bitcoin_rpc_unreachable") from exc
        if len(raw) > max_response:
            raise NodeAgentError("bitcoin_rpc_response_too_large")
        try:
            body = json.loads(raw, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            raise NodeAgentError("invalid_bitcoin_rpc_response") from exc
        if body.get("error"):
            raise NodeAgentError(f"bitcoin_rpc_error:{body['error']}")
        return body.get("result")

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in RPC_METHODS:
            raise NodeAgentError("bitcoin_rpc_method_not_allowed")
        return self._call_url(self.url, method, params)

    def wallet_call(self, wallet: str, method: str, params: list[Any]) -> Any:
        if method not in WALLET_RPC_METHODS:
            raise NodeAgentError("bitcoin_wallet_rpc_method_not_allowed")
        wallet = str(wallet or "").strip()
        if not wallet or len(wallet) > 128 or wallet in {".", ".."}:
            raise NodeAgentError("invalid_bitcoin_watch_wallet")
        wallet_url = f"{self.url}/wallet/{quote(wallet, safe='')}"
        return self._call_url(wallet_url, method, params)


class AdapterClient:
    def __init__(self) -> None:
        self.base_url = _https_adapter_url(
            os.getenv(
                "BTC_ADAPTER_URL",
                "https://thronos-btc-api-adapter-production.up.railway.app",
            )
        )
        self.token = os.getenv("BTC_ADAPTER_NODE_AGENT_TOKEN", "").strip()
        self.timeout_seconds = max(
            1.0, float(os.getenv("BTC_ADAPTER_TIMEOUT_SECONDS", "10"))
        )
        self.max_retries = max(0, min(5, int(os.getenv("BTC_ADAPTER_MAX_RETRIES", "3"))))
        self.retry_backoff_seconds = max(
            0.0, float(os.getenv("BTC_ADAPTER_RETRY_BACKOFF_SECONDS", "0.5"))
        )

    def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        failure_code: str,
        rejection_code: str,
    ) -> tuple[int, bytes]:
        """POST with bounded retries, reusing the same payload/sequence.

        A retry never allocates a new observer sequence. This makes transient
        HTTPS failures safe for the adapter's monotonic stale/replay guard.
        Authentication and validation failures are never retried.
        """
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        for attempt in range(self.max_retries + 1):
            req = Request(
                f"{self.base_url}{path}",
                data=encoded,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-Node-Agent-Token": self.token,
                    # Railway/proxy layers have historically preserved the
                    # standard Authorization header more reliably than a
                    # custom header.  Send both forms; the adapter accepts
                    # either and never treats a missing token as anonymous.
                    "Authorization": f"Bearer {self.token}",
                },
            )
            try:
                with urlopen(req, timeout=self.timeout_seconds) as response:
                    raw = response.read(1024 * 1024 + 1)
                    status = int(getattr(response, "status", 200))
                if 200 <= status < 300 and len(raw) <= 1024 * 1024:
                    return status, raw
                retryable = status in {408, 429} or 500 <= status < 600
                if retryable and attempt < self.max_retries:
                    time.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                raise NodeAgentError(rejection_code)
            except HTTPError as exc:
                retryable = exc.code in {408, 429} or 500 <= exc.code < 600
                if retryable and attempt < self.max_retries:
                    time.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                raise NodeAgentError(rejection_code) from exc
            except (TimeoutError, socket.timeout, URLError, OSError) as exc:
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                raise NodeAgentError(failure_code) from exc

        raise NodeAgentError(failure_code)

    def push_tip(
        self,
        *,
        height: int,
        block_hash: str,
        sequence: int,
        status: dict[str, Any] | None = None,
    ) -> None:
        if not self.token:
            raise NodeAgentError("btc_adapter_node_agent_token_missing")
        payload: dict[str, Any] = {
            "height": height,
            "hash": block_hash,
            "sequence": sequence,
        }
        if status is not None:
            payload["status"] = dict(status)
        self._post_json(
            "/api/node-agent/tip",
            payload,
            failure_code="btc_adapter_push_failed",
            rejection_code="btc_adapter_rejected_tip",
        )


    def push_deposit(self, payload: dict[str, Any]) -> str:
        if not self.token:
            raise NodeAgentError("btc_adapter_node_agent_token_missing")
        _status, raw = self._post_json(
            "/api/node-agent/deposits",
            payload,
            failure_code="btc_adapter_deposit_push_failed",
            rejection_code="btc_adapter_rejected_deposit",
        )
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise NodeAgentError("btc_adapter_invalid_deposit_ack") from exc
        if not isinstance(body, dict) or body.get("accepted") is not True:
            raise NodeAgentError("btc_adapter_invalid_deposit_ack")
        if body.get("credit_applied") is not False:
            raise NodeAgentError("btc_adapter_unexpected_credit_side_effect")
        result = str(body.get("status") or "")
        if result not in {"accepted", "duplicate"}:
            raise NodeAgentError("btc_adapter_invalid_deposit_ack")
        return result


def load_watch_registry(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        raise NodeAgentError("btc_watch_registry_not_found")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise NodeAgentError("invalid_btc_watch_registry") from exc
    if not isinstance(data, dict):
        raise NodeAgentError("invalid_btc_watch_registry")
    result: dict[str, str] = {}
    for address, owner_ref in data.items():
        address = str(address).strip()
        owner_ref = str(owner_ref).strip()
        if not address or not owner_ref or len(address) > 128 or len(owner_ref) > 200:
            raise NodeAgentError("invalid_btc_watch_registry_entry")
        result[address] = owner_ref
    return result


class LocalBitcoinNodeAgent:
    def __init__(
        self,
        *,
        db_path: str,
        watch_registry: dict[str, str],
        rpc: BitcoinCoreRpc | None = None,
        adapter: AdapterClient | None = None,
        minimum_confirmations: int = 6,
    ) -> None:
        self.rpc = rpc or BitcoinCoreRpc()
        self.adapter = adapter or AdapterClient()
        self.db_path = db_path
        self.watch_registry = dict(watch_registry)
        self.minimum_confirmations = int(minimum_confirmations)
        if self.minimum_confirmations < 1:
            raise NodeAgentError("invalid_btc_minimum_confirmations")
        self.store = BtcObserverStore(db_path)
        self.observer = (
            BtcObserver(
                self.rpc,
                self.store,
                watch_registry,
                minimum_confirmations=self.minimum_confirmations,
            )
            if watch_registry
            else None
        )
        self.outbox: BtcDepositOutbox | None = None
        self.network = ""
        self.genesis_hash = ""
        self.pruned = False
        self.prune_height = 0
        self.watch_wallet = os.getenv("BTC_WATCH_WALLET", "").strip()
        self.mempool_max_transactions = min(
            1_000_000,
            max(1, int(os.getenv("BTC_STARTUP_MEMPOOL_MAX_TXS", "100000"))),
        )
        self.mempool_batch_size = min(
            1_000,
            max(1, int(os.getenv("BTC_MEMPOOL_RPC_BATCH_SIZE", "250"))),
        )
        self.mempool_rpc_concurrency = min(
            16,
            max(1, int(os.getenv("BTC_MEMPOOL_RPC_CONCURRENCY", "8"))),
        )
        self.watch_wallet_page_size = min(
            1_000,
            max(1, int(os.getenv("BTC_WATCH_WALLET_PAGE_SIZE", "500"))),
        )
        self.watch_wallet_max_pages = min(
            20_000,
            max(1, int(os.getenv("BTC_WATCH_WALLET_MAX_PAGES", "10000"))),
        )
        self.recovery_heartbeat_seconds = min(
            60,
            max(5, int(os.getenv("BTC_RECONCILIATION_HEARTBEAT_SECONDS", "15"))),
        )
        self.recovery_active = False
        self._last_recovery_heartbeat = 0.0
        self.last_recovery: dict[str, int] = {
            "blocks_scanned": 0,
            "matched_outputs": 0,
            "mempool_transactions": 0,
        }
        self.delivery_enabled = os.getenv(
            "BTC_DEPOSIT_DELIVERY_ENABLED", "0"
        ).strip().lower() in {"1", "true", "yes", "on"}
        self._zmq_sequences: dict[bytes, int] = {}

    @staticmethod
    def _mempool_fingerprint(txids: list[str]) -> str:
        digest = hashlib.sha256()
        for txid in sorted(txids):
            digest.update(txid.encode("ascii"))
            digest.update(b"\n")
        return digest.hexdigest()

    def _wallet_call(self, method: str, params: list[Any]) -> Any:
        if not self.watch_wallet:
            raise NodeAgentError("btc_watch_wallet_not_configured")
        wallet_call = getattr(self.rpc, "wallet_call", None)
        if not callable(wallet_call):
            raise NodeAgentError("btc_watch_wallet_rpc_unavailable")
        try:
            return wallet_call(self.watch_wallet, method, params)
        except NodeAgentError:
            raise
        except Exception as exc:
            raise NodeAgentError("btc_watch_wallet_rpc_failed") from exc

    def _recovery_progress(self) -> dict[str, Any] | None:
        return self.store.recovery_progress()

    def _heartbeat_during_recovery(self, *, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_recovery_heartbeat < self.recovery_heartbeat_seconds:
            return
        try:
            self.publish_heartbeat()
            self._last_recovery_heartbeat = now
        except NodeAgentError as exc:
            # Recovery remains read-only and resumable even if the public
            # adapter is briefly unavailable.  The next interval retries the
            # same liveness path with a fresh monotonic sequence.
            logger.error("BTC recovery heartbeat failed: %s", exc)

    def _set_reconciliation_required(self, *, error: str | None = None) -> None:
        self.store.set_meta_int("observer_reconciliation_required", 1)
        if error:
            logger.error("BTC reconciliation required: %s", error)

    def preflight(self) -> dict[str, Any]:
        info = self.rpc.call("getblockchaininfo", [])
        if not isinstance(info, dict):
            raise NodeAgentError("invalid_getblockchaininfo")
        if info.get("chain") != "main":
            raise NodeAgentError("bitcoin_node_not_mainnet")
        if bool(info.get("initialblockdownload")):
            raise NodeAgentError("bitcoin_node_still_syncing")

        blocks = info.get("blocks")
        headers = info.get("headers")
        if (
            isinstance(blocks, bool) or not isinstance(blocks, int)
            or isinstance(headers, bool) or not isinstance(headers, int)
            or blocks < 0 or headers < 0 or blocks != headers
        ):
            raise NodeAgentError("bitcoin_node_tip_not_synced")

        genesis_hash = str(self.rpc.call("getblockhash", [0]) or "").lower()
        if len(genesis_hash) != 64 or any(
            ch not in "0123456789abcdef" for ch in genesis_hash
        ):
            raise NodeAgentError("invalid_bitcoin_genesis_hash")

        for address in self.watch_registry:
            result = self.rpc.call("validateaddress", [address])
            if not isinstance(result, dict) or result.get("isvalid") is not True:
                raise NodeAgentError("invalid_or_wrong_network_watch_address")

        self.network = "main"
        self.genesis_hash = genesis_hash
        self.pruned = bool(info.get("pruned"))
        self.prune_height = int(info.get("pruneheight") or 0)
        self.outbox = BtcDepositOutbox(
            self.db_path,
            network=self.network,
            genesis_hash=self.genesis_hash,
        )

        return {
            "chain": "main",
            "genesis_hash": genesis_hash,
            "blocks": blocks,
            "pruned": bool(info.get("pruned")),
            "prune_height": self.prune_height,
            "synced": True,
        }

    def reconciliation_required(self) -> bool:
        return any(
            self.store.get_meta_int(key) != 0
            for key in ("observer_reconciliation_required", "zmq_gap_detected")
        )

    def status_snapshot(
        self, *, tip: tuple[int, str] | None = None
    ) -> dict[str, Any]:
        """Return non-sensitive liveness/readiness diagnostics.

        ``financial_settlement_ready`` is intentionally always false here:
        this agent observes and delivers evidence only; it never credits a
        wallet or settles funds.
        """
        checkpoint = self.store.checkpoint()
        current_height = tip[0] if tip else None
        checkpoint_height = (
            int(checkpoint["block_height"]) if checkpoint is not None else None
        )
        flags = {
            "observer_reconciliation_required": self.store.get_meta_int(
                "observer_reconciliation_required"
            ),
            "zmq_gap_detected": self.store.get_meta_int("zmq_gap_detected"),
        }
        outbox_blocked = self.store.get_meta_int("outbox_blocked") != 0
        progress = self._recovery_progress() or {}
        reconciliation = self.recovery_active or any(value != 0 for value in flags.values())
        if reconciliation:
            mode = "degraded_reconciliation_required"
        elif outbox_blocked:
            mode = "degraded_outbox_blocked"
        else:
            mode = "healthy"
        return {
            "mode": mode,
            "node_connected": True,
            "observer_configured": self.observer is not None,
            "observer_ready": self.observer is not None and not reconciliation,
            "reconciliation_required": reconciliation,
            "reconciliation_flags": flags,
            "checkpoint_height": checkpoint_height,
            "checkpoint_lag": (
                max(0, current_height - checkpoint_height)
                if current_height is not None and checkpoint_height is not None
                else None
            ),
            "outbox_blocked": outbox_blocked,
            "delivery_enabled": self.delivery_enabled,
            "deposit_delivery_ready": (
                self.delivery_enabled
                and self.observer is not None
                and not reconciliation
                and not outbox_blocked
            ),
            "financial_settlement_ready": False,
            # Keep diagnostics flat because the Railway adapter stores each
            # trusted value independently.  Values are bounded/validated at
            # the adapter boundary; no wallet credentials or descriptors are
            # ever included in the heartbeat.
            "recovery_kind": progress.get("kind"),
            "recovery_phase": progress.get("phase"),
            "recovery_cursor": int(progress.get("cursor", 0) or 0),
            "recovery_processed": int(progress.get("processed", 0) or 0),
            "recovery_total": int(progress.get("snapshot_total", 0) or 0),
            "recovery_coverage_complete": bool(progress.get("coverage_complete", 0)),
            "mempool_coverage_complete": bool(
                progress.get("mempool_coverage_complete", 0)
            ),
            "historical_coverage_complete": bool(
                progress.get("historical_coverage_complete", 0)
            ),
            "recovery_last_error": progress.get("last_error"),
            "watch_wallet_configured": bool(self.watch_wallet),
        }

    def current_tip(self) -> tuple[int, str]:
        raw_height = self.rpc.call("getblockcount", [])
        if isinstance(raw_height, bool) or not isinstance(raw_height, int) or raw_height < 0:
            raise NodeAgentError("invalid_bitcoin_tip_height")
        height = raw_height
        block_hash = str(self.rpc.call("getblockhash", [height])).lower()
        if len(block_hash) != 64 or any(ch not in "0123456789abcdef" for ch in block_hash):
            raise NodeAgentError("invalid_bitcoin_tip_hash")
        return height, block_hash

    def publish_tip(self) -> tuple[int, str, int]:
        height, block_hash = self.current_tip()
        sequence = self.store.next_sequence()
        self.adapter.push_tip(
            height=height,
            block_hash=block_hash,
            sequence=sequence,
            status=self.status_snapshot(tip=(height, block_hash)),
        )
        if not self.reconciliation_required() and not self.recovery_active:
            self.store.save_checkpoint(height, block_hash, observed_at=int(time.time()))
        else:
            logger.warning(
                "Reconciliation required; tip published as heartbeat but checkpoint was not advanced"
            )
        return height, block_hash, sequence

    def publish_heartbeat(self) -> tuple[int, str, int]:
        """Refresh adapter liveness without advancing the observer checkpoint."""
        height, block_hash = self.current_tip()
        sequence = self.store.next_sequence()
        self.adapter.push_tip(
            height=height,
            block_hash=block_hash,
            sequence=sequence,
            status=self.status_snapshot(tip=(height, block_hash)),
        )
        return height, block_hash, sequence

    def enqueue_confirmed_deposits(self) -> int:
        if self.observer is None or self.outbox is None:
            return 0
        if self.recovery_active:
            raise BtcDepositOutboxError("btc_observer_recovery_in_progress")
        return self.outbox.enqueue_confirmed(
            minimum_confirmations=self.minimum_confirmations
        )

    def try_enqueue_confirmed_deposits(self) -> int:
        """Queue evidence without allowing outbox failure to kill observation."""
        try:
            queued = self.enqueue_confirmed_deposits()
        except BtcDepositOutboxError as exc:
            self.store.set_meta_int("outbox_blocked", 1)
            logger.error("BTC deposit outbox blocked; observation remains active: %s", exc)
            return 0
        self.store.set_meta_int("outbox_blocked", 0)
        return queued

    def deliver_outbox(self, *, limit: int = 10) -> int:
        if not self.delivery_enabled or self.outbox is None:
            return 0
        delivered = 0
        for _ in range(max(1, int(limit))):
            try:
                item = self.outbox.claim_next()
            except BtcDepositOutboxError as exc:
                self.store.set_meta_int("outbox_blocked", 1)
                logger.error("BTC deposit outbox blocked; heartbeat remains active: %s", exc)
                return delivered
            if item is None:
                break
            try:
                self.adapter.push_deposit(item.payload)
                self.outbox.acknowledge(item.idempotency_key)
                delivered += 1
            except (NodeAgentError, BtcDepositOutboxError) as exc:
                self.outbox.fail(item.idempotency_key, str(exc))
                logger.error(
                    "BTC deposit outbox delivery failed closed key=%s",
                    item.idempotency_key,
                )
                break
        if delivered or self.outbox.counts().get("pending", 0) == 0:
            self.store.set_meta_int("outbox_blocked", 0)
        return delivered


    def recover_from_checkpoint(self) -> tuple[int, int]:
        """Backfill blocks missed while the local agent was offline.

        Only a bounded recent gap is replayed.  Progress is durable and the
        heartbeat is refreshed between blocks/batches, so a long recovery does
        not make the node appear offline.  A checkpoint reorg or excessive gap
        fails closed instead of guessing across a pruned boundary.  This method
        never enqueues or delivers deposits; recovery and settlement are
        deliberately separate phases.
        """
        if self.observer is None:
            return (0, 0)

        self.recovery_active = True
        try:
            checkpoint = self.store.checkpoint()
            if not checkpoint:
                matched_outputs = self.recover_startup_mempool()
                self.last_recovery = {
                    "blocks_scanned": 0,
                    "matched_outputs": matched_outputs,
                    "mempool_transactions": matched_outputs,
                }
                return (0, matched_outputs)

            self._heartbeat_during_recovery(force=True)
            current_height, current_hash = self.current_tip()
            previous_height = int(checkpoint["block_height"])
            previous_hash = str(checkpoint["block_hash"]).lower()
            max_blocks = max(1, int(os.getenv("BTC_BACKFILL_MAX_BLOCKS", "144")))

            if self.pruned and self.prune_height and previous_height < self.prune_height:
                self._set_reconciliation_required(error="btc_checkpoint_below_prune_boundary")
                raise NodeAgentError("btc_checkpoint_below_prune_boundary")

            if previous_height > current_height:
                self._set_reconciliation_required(error="btc_checkpoint_ahead_of_chain")
                raise NodeAgentError("btc_checkpoint_ahead_of_chain")

            canonical_previous = str(
                self.rpc.call("getblockhash", [previous_height])
            ).lower()
            if canonical_previous != previous_hash:
                self._set_reconciliation_required(
                    error="btc_checkpoint_reorg_requires_manual_reconciliation"
                )
                self.observer.reconcile_tip()
                raise NodeAgentError("btc_checkpoint_reorg_requires_manual_reconciliation")

            gap = current_height - previous_height
            if gap > max_blocks:
                self._set_reconciliation_required(error="btc_checkpoint_gap_exceeds_backfill_limit")
                raise NodeAgentError("btc_checkpoint_gap_exceeds_backfill_limit")

            target_fingerprint = f"{previous_height}:{previous_hash}:{current_height}:{current_hash}"
            progress = self._recovery_progress() or {}
            resume = (
                progress.get("kind") == "blocks"
                and progress.get("snapshot_fingerprint") == target_fingerprint
                and int(progress.get("cursor", 0) or 0) >= previous_height + 1
                and int(progress.get("cursor", 0) or 0) <= current_height + 1
            )
            next_height = int(progress.get("cursor", previous_height + 1)) if resume else previous_height + 1
            blocks_scanned = int(progress.get("processed", 0) or 0) if resume else 0
            matched_outputs = int(progress.get("matched", 0) or 0) if resume else 0
            started_at = int(progress.get("started_at", time.time())) if resume else int(time.time())
            self.store.save_recovery_progress(
                kind="blocks",
                snapshot_fingerprint=target_fingerprint,
                snapshot_total=gap,
                cursor=next_height,
                processed=blocks_scanned,
                matched=matched_outputs,
                coverage_complete=0,
                phase="blocks_scanning",
                last_error=None,
                started_at=started_at,
                updated_at=int(time.time()),
            )

            for height in range(next_height, current_height + 1):
                block_hash = str(self.rpc.call("getblockhash", [height])).lower()
                block = self.rpc.call("getblock", [block_hash, 2])
                if not isinstance(block, dict):
                    self._set_reconciliation_required(error="getblock_failed")
                    raise NodeAgentError("getblock_failed")
                matched_outputs += len(self.observer.observe_block(block))
                blocks_scanned += 1
                self.store.save_recovery_progress(
                    kind="blocks",
                    snapshot_fingerprint=target_fingerprint,
                    snapshot_total=gap,
                    cursor=height + 1,
                    processed=blocks_scanned,
                    matched=matched_outputs,
                    coverage_complete=0,
                    phase="blocks_scanning",
                    last_error=None,
                    started_at=started_at,
                    updated_at=int(time.time()),
                )
                self._heartbeat_during_recovery()

            final_height, final_hash = self.current_tip()
            if final_height != current_height or final_hash != current_hash:
                self._set_reconciliation_required(error="btc_tip_changed_during_recovery")
                self.store.save_recovery_progress(
                    kind="blocks",
                    snapshot_fingerprint=target_fingerprint,
                    snapshot_total=gap,
                    cursor=current_height + 1,
                    processed=blocks_scanned,
                    matched=matched_outputs,
                    coverage_complete=0,
                    phase="blocks_tip_changed",
                    last_error="btc_tip_changed_during_recovery",
                    started_at=started_at,
                    updated_at=int(time.time()),
                )
                raise NodeAgentError("btc_tip_changed_during_recovery")

            self.observer.reconcile_tip()
            self.store.save_recovery_progress(
                kind="blocks",
                snapshot_fingerprint=target_fingerprint,
                snapshot_total=gap,
                cursor=current_height + 1,
                processed=blocks_scanned,
                matched=matched_outputs,
                coverage_complete=1,
                phase="blocks_complete",
                last_error=None,
                started_at=started_at,
                updated_at=int(time.time()),
            )
            mempool_matches = self.recover_startup_mempool()
            matched_outputs += mempool_matches
            self.last_recovery = {
                "blocks_scanned": blocks_scanned,
                "matched_outputs": matched_outputs,
                "mempool_transactions": mempool_matches,
            }
            return blocks_scanned, matched_outputs
        finally:
            self.recovery_active = False

    def recover_startup_mempool(self) -> int:
        """Re-observe currently retained mempool transactions after restart.

        A pruned node can safely answer this for transactions still in its
        mempool.  The snapshot is processed in bounded batches with bounded
        RPC concurrency and a durable cursor.  A second snapshot verifies that
        the set did not change while it was being read.  A watch-only wallet is
        used first when configured, but global recovery remains mandatory when
        reconciliation is already required or wallet coverage is incomplete.
        """
        if self.observer is None:
            return 0

        had_reconciliation = self.reconciliation_required()
        wallet_result = None
        if self.watch_wallet:
            try:
                wallet_result = self.reconcile_watch_wallet()
            except NodeAgentError as exc:
                # The wallet is an optimization, never the sole recovery
                # authority. Fall back to the global retained-mempool scan,
                # while preserving a durable degraded flag for operator
                # review of the wallet coverage failure.
                self._set_reconciliation_required(
                    error=f"btc_watch_wallet_recovery_failed:{str(exc)[:120]}"
                )
                logger.error("Watch-only wallet recovery unavailable; using global mempool scan: %s", exc)
        if (
            wallet_result
            and wallet_result.get("mempool_coverage_complete")
            and not had_reconciliation
            and not self.reconciliation_required()
        ):
            return int(wallet_result.get("matched", 0))

        raw_ids = self.rpc.call("getrawmempool", [False])
        if not isinstance(raw_ids, list):
            self._set_reconciliation_required(error="invalid_bitcoin_mempool_snapshot")
            raise NodeAgentError("invalid_bitcoin_mempool_snapshot")

        normalized: list[str] = []
        incomplete = False
        for raw_txid in raw_ids:
            txid = str(raw_txid).strip().lower()
            if len(txid) != 64 or any(ch not in "0123456789abcdef" for ch in txid):
                incomplete = True
                continue
            normalized.append(txid)
        if len(normalized) > self.mempool_max_transactions:
            self._set_reconciliation_required(error="btc_startup_mempool_snapshot_exceeds_limit")
            raise NodeAgentError("btc_startup_mempool_snapshot_exceeds_limit")
        if len(set(normalized)) != len(normalized):
            incomplete = True
        normalized = sorted(set(normalized))
        if normalized:
            self._heartbeat_during_recovery(force=True)
        fingerprint = self._mempool_fingerprint(normalized)
        now = int(time.time())
        progress = self._recovery_progress() or {}
        resume = (
            progress.get("kind") == "mempool"
            and progress.get("snapshot_fingerprint") == fingerprint
            and 0 <= int(progress.get("cursor", 0) or 0) <= len(normalized)
        )
        cursor = int(progress.get("cursor", 0) or 0) if resume else 0
        matched = int(progress.get("matched", 0) or 0) if resume else 0
        processed = int(progress.get("processed", 0) or 0) if resume else 0
        started_at = int(progress.get("started_at", now)) if resume else now
        self.store.save_recovery_progress(
            kind="mempool",
            snapshot_fingerprint=fingerprint,
            snapshot_total=len(normalized),
            cursor=cursor,
            processed=processed,
            matched=matched,
            coverage_complete=0,
            phase="mempool_scanning",
            last_error=None,
            started_at=started_at,
            updated_at=now,
        )

        def read_one(txid: str) -> tuple[str, dict[str, Any] | None, str | None]:
            try:
                raw = self.rpc.call("getrawtransaction", [txid, True])
                if not isinstance(raw, dict):
                    return txid, None, "invalid_transaction_response"
                return txid, raw, None
            except Exception as exc:
                return txid, None, str(exc)[:160]

        with ThreadPoolExecutor(max_workers=self.mempool_rpc_concurrency) as pool:
            while cursor < len(normalized):
                batch = normalized[cursor:cursor + self.mempool_batch_size]
                for txid, raw, error in pool.map(read_one, batch):
                    if error or raw is None:
                        incomplete = True
                        continue
                    try:
                        matched += len(self.observer.observe_decoded_transaction(raw))
                    except BtcObserverError:
                        incomplete = True
                cursor += len(batch)
                processed += len(batch)
                self.store.save_recovery_progress(
                    kind="mempool",
                    snapshot_fingerprint=fingerprint,
                    snapshot_total=len(normalized),
                    cursor=cursor,
                    processed=processed,
                    matched=matched,
                    coverage_complete=0,
                    phase="mempool_scanning",
                    last_error="transaction_lookup_incomplete" if incomplete else None,
                    started_at=started_at,
                    updated_at=int(time.time()),
                )
                self._heartbeat_during_recovery()

        final_ids = self.rpc.call("getrawmempool", [False])
        if not isinstance(final_ids, list):
            incomplete = True
        else:
            final_normalized: list[str] = []
            for raw_txid in final_ids:
                txid = str(raw_txid).strip().lower()
                if len(txid) != 64 or any(ch not in "0123456789abcdef" for ch in txid):
                    incomplete = True
                    continue
                final_normalized.append(txid)
            final_normalized = sorted(set(final_normalized))
            if self._mempool_fingerprint(final_normalized) != fingerprint:
                incomplete = True

        if incomplete:
            self._set_reconciliation_required(
                error="startup_mempool_coverage_incomplete"
            )
        self.store.save_recovery_progress(
            kind="mempool",
            snapshot_fingerprint=fingerprint,
            snapshot_total=len(normalized),
            cursor=cursor,
            processed=processed,
            matched=matched,
            coverage_complete=0 if incomplete else 1,
            phase="mempool_incomplete" if incomplete else "mempool_complete",
            last_error="startup_mempool_coverage_incomplete" if incomplete else None,
            started_at=started_at,
            updated_at=int(time.time()),
        )
        return matched

    def reconcile_watch_wallet(self) -> dict[str, Any]:
        """Use the configured descriptor wallet as a targeted read-only path.

        The wallet can prove current wallet/mempool coverage only when it is
        synced, every configured address is owned by the wallet, and
        ``listtransactions`` pagination completes.  A descriptor imported with
        ``timestamp=now`` is explicitly *not* treated as complete historical
        coverage.  The method never clears reconciliation flags.
        """
        if not self.watch_wallet:
            return {}
        if self.observer is None:
            return {"mempool_coverage_complete": False, "matched": 0}

        self._heartbeat_during_recovery(force=True)

        tip_height, tip_hash = self.current_tip()
        info = self._wallet_call("getwalletinfo", [])
        if not isinstance(info, dict):
            raise NodeAgentError("invalid_btc_watch_wallet_info")
        descriptors_result = self._wallet_call("listdescriptors", [False])
        descriptors = (
            descriptors_result.get("descriptors")
            if isinstance(descriptors_result, dict)
            else None
        )
        if not isinstance(descriptors, list) or not descriptors:
            raise NodeAgentError("btc_watch_wallet_descriptors_unavailable")

        historical_complete = True
        for descriptor in descriptors:
            if not isinstance(descriptor, dict):
                historical_complete = False
                continue
            timestamp = descriptor.get("timestamp")
            try:
                historical_complete = historical_complete and int(timestamp) == 0
            except (TypeError, ValueError):
                historical_complete = False

        watched_addresses_verified = True
        for address in self.watch_registry:
            address_info = self._wallet_call("getaddressinfo", [address])
            if not isinstance(address_info, dict) or address_info.get("ismine") is not True:
                watched_addresses_verified = False

        last_processed = info.get("lastprocessedblock")
        try:
            last_processed_height = int(last_processed.get("height", -1)) if isinstance(last_processed, dict) else -1
        except (TypeError, ValueError):
            last_processed_height = -1
        wallet_synced = (
            info.get("scanning") is False
            and last_processed_height == tip_height
            and isinstance(last_processed, dict)
            and str(last_processed.get("hash", "")).lower() == tip_hash
        )
        txcount = int(info.get("txcount", 0) or 0)
        fingerprint = f"wallet:{self.watch_wallet}:{tip_height}:{tip_hash}:{txcount}:{len(descriptors)}"
        old = self._recovery_progress() or {}
        resume = (
            old.get("kind") == "wallet"
            and old.get("snapshot_fingerprint") == fingerprint
            and int(old.get("cursor", 0) or 0) >= 0
        )
        skip = int(old.get("cursor", 0) or 0) if resume else 0
        pages = int(old.get("transaction_pages", 0) or 0) if resume else 0
        processed = int(old.get("processed", 0) or 0) if resume else 0
        matched = int(old.get("matched", 0) or 0) if resume else 0
        conflicts = int(old.get("conflicts", 0) or 0) if resume else 0
        spent_outputs = int(old.get("spent_outputs", 0) or 0) if resume else 0
        reorgs = int(old.get("reorgs", 0) or 0) if resume else 0
        started_at = int(old.get("started_at", time.time())) if resume else int(time.time())
        pagination_complete = False
        incomplete = not wallet_synced or not watched_addresses_verified

        while pages < self.watch_wallet_max_pages:
            entries = self._wallet_call(
                "listtransactions",
                ["*", self.watch_wallet_page_size, skip, True],
            )
            if not isinstance(entries, list):
                incomplete = True
                break
            if not entries:
                pagination_complete = True
                break

            for entry in entries:
                if not isinstance(entry, dict):
                    incomplete = True
                    continue
                category = str(entry.get("category", "")).lower()
                confirmations_raw = entry.get("confirmations", 0)
                try:
                    confirmations = int(confirmations_raw)
                except (TypeError, ValueError):
                    incomplete = True
                    continue
                wallet_conflicts = entry.get("walletconflicts") or []
                if category == "conflicted" or confirmations < 0 or wallet_conflicts:
                    conflicts += 1
                    continue
                if category in {"send", "move"} and entry.get("vout") is not None:
                    spent_outputs += 1

                address = str(entry.get("address") or "").strip()
                if address not in self.watch_registry or category not in {"receive", ""}:
                    continue
                txid = str(entry.get("txid") or "").strip().lower()
                if len(txid) != 64 or any(ch not in "0123456789abcdef" for ch in txid):
                    incomplete = True
                    continue
                try:
                    vout = int(entry.get("vout"))
                    amount_btc = Decimal(str(entry.get("amount")))
                    amount_sats = int((amount_btc * Decimal("100000000")).to_integral_exact())
                    if vout < 0 or amount_sats <= 0:
                        raise ValueError
                except (TypeError, ValueError, InvalidOperation):
                    incomplete = True
                    continue

                block_hash = str(entry.get("blockhash") or "").strip().lower() or None
                block_height = entry.get("blockheight")
                if block_hash and block_height is None:
                    try:
                        header = self.rpc.call("getblockheader", [block_hash, True])
                        block_height = header.get("height") if isinstance(header, dict) else None
                    except Exception:
                        incomplete = True
                        continue
                try:
                    block_height = int(block_height) if block_height is not None else None
                except (TypeError, ValueError):
                    incomplete = True
                    continue

                raw = {
                    "txid": txid,
                    "vout": [{
                        "n": vout,
                        "value": format(amount_btc, "f"),
                        "scriptPubKey": {"address": address},
                    }],
                }
                try:
                    matched += len(self.observer.observe_decoded_transaction(
                        raw,
                        confirmations=max(0, confirmations),
                        block_hash=block_hash,
                        block_height=block_height,
                    ))
                except BtcObserverError:
                    incomplete = True

                try:
                    details = self._wallet_call("gettransaction", [txid, True, True])
                except NodeAgentError:
                    incomplete = True
                    continue
                if isinstance(details, dict):
                    detail_conflicts = details.get("walletconflicts") or []
                    if detail_conflicts:
                        conflicts += 1
                    decoded = details.get("decoded")
                    if isinstance(decoded, dict):
                        try:
                            matched += len(self.observer.observe_decoded_transaction(
                                decoded,
                                confirmations=max(0, int(details.get("confirmations", confirmations) or 0)),
                                block_hash=block_hash,
                                block_height=block_height,
                            ))
                        except (BtcObserverError, TypeError, ValueError):
                            incomplete = True

            skip += len(entries)
            processed += len(entries)
            pages += 1
            self.store.save_recovery_progress(
                kind="wallet",
                snapshot_fingerprint=fingerprint,
                snapshot_total=txcount,
                cursor=skip,
                processed=processed,
                matched=matched,
                coverage_complete=0,
                phase="wallet_scanning",
                wallet_name=self.watch_wallet,
                wallet_tip_height=tip_height,
                wallet_tip_hash=tip_hash,
                descriptor_count=len(descriptors),
                historical_coverage_complete=int(historical_complete),
                mempool_coverage_complete=0,
                transaction_pages=pages,
                conflicts=conflicts,
                spent_outputs=spent_outputs,
                reorgs=reorgs,
                last_error="wallet_coverage_incomplete" if incomplete else None,
                started_at=started_at,
                updated_at=int(time.time()),
            )
            self._heartbeat_during_recovery()
            if len(entries) < self.watch_wallet_page_size:
                pagination_complete = True
                break

        if pages >= self.watch_wallet_max_pages and not pagination_complete:
            incomplete = True

        try:
            reconciled = self.observer.reconcile_tip()
            reorgs += sum(1 for event in reconciled if event.state == "reorged")
        except BtcObserverError:
            incomplete = True

        final_info = self._wallet_call("getwalletinfo", [])
        if isinstance(final_info, dict):
            final_last = final_info.get("lastprocessedblock")
            if final_info.get("txcount", 0) != txcount or (
                isinstance(final_last, dict)
                and str(final_last.get("hash", "")).lower() != tip_hash
            ):
                incomplete = True
        else:
            incomplete = True

        mempool_coverage_complete = (
            wallet_synced
            and watched_addresses_verified
            and pagination_complete
            and not incomplete
        )
        coverage_complete = (
            mempool_coverage_complete
            and historical_complete
            and conflicts == 0
            and reorgs == 0
        )
        phase = "wallet_complete" if coverage_complete else (
            "wallet_current_coverage" if mempool_coverage_complete else "wallet_incomplete"
        )
        self.store.save_recovery_progress(
            kind="wallet",
            snapshot_fingerprint=fingerprint,
            snapshot_total=txcount,
            cursor=skip,
            processed=processed,
            matched=matched,
            coverage_complete=int(coverage_complete),
            phase=phase,
            wallet_name=self.watch_wallet,
            wallet_tip_height=tip_height,
            wallet_tip_hash=tip_hash,
            descriptor_count=len(descriptors),
            historical_coverage_complete=int(historical_complete),
            mempool_coverage_complete=int(mempool_coverage_complete),
            transaction_pages=pages,
            conflicts=conflicts,
            spent_outputs=spent_outputs,
            reorgs=reorgs,
            last_error=None if coverage_complete else "wallet_coverage_incomplete",
            started_at=started_at,
            updated_at=int(time.time()),
        )
        return {
            "matched": matched,
            "wallet_synced": wallet_synced,
            "watched_addresses_verified": watched_addresses_verified,
            "historical_coverage_complete": historical_complete,
            "mempool_coverage_complete": mempool_coverage_complete,
            "coverage_complete": coverage_complete,
            "conflicts": conflicts,
            "spent_outputs": spent_outputs,
            "reorgs": reorgs,
        }

    def _check_zmq_message_sequence(self, topic: bytes, raw_seq: bytes) -> bool:
        """Return True when Bitcoin Core's per-topic ZMQ sequence has a gap."""
        if len(raw_seq) != 4:
            raise NodeAgentError("invalid_zmq_message_sequence")
        current = struct.unpack("<I", raw_seq)[0]
        previous = self._zmq_sequences.get(topic)
        self._zmq_sequences[topic] = current
        if previous is None:
            return False
        return current != ((previous + 1) & 0xFFFFFFFF)

    def handle_sequence(self, body: bytes) -> dict[str, Any]:
        """Handle Bitcoin Core sequence A/R/C/D notifications.

        A/R include a mempool sequence number; C/D are block connect/disconnect.
        """
        if len(body) not in (33, 41):
            raise NodeAgentError("invalid_zmq_sequence_body")

        object_hash = body[:32].hex()
        label = chr(body[32])
        mempool_sequence = (
            struct.unpack("<Q", body[33:41])[0] if len(body) == 41 else None
        )

        if label in ("A", "R") and len(body) != 41:
            raise NodeAgentError("invalid_zmq_mempool_sequence_body")
        if label in ("C", "D") and len(body) != 33:
            raise NodeAgentError("invalid_zmq_block_sequence_body")
        if label not in ("A", "R", "C", "D"):
            raise NodeAgentError("unsupported_zmq_sequence_label")

        changed = 0
        if self.observer is not None and label == "A":
            # getrawtransaction without txindex is sufficient for mempool txs.
            raw = self.rpc.call("getrawtransaction", [object_hash, True])
            if isinstance(raw, dict):
                changed = len(self.observer.observe_decoded_transaction(raw))
        elif self.observer is not None and label == "R":
            rows = self.store.mark_mempool_removed(
                object_hash, observed_at=int(time.time())
            )
            changed = len([row for row in rows if row.block_hash is None])
        elif self.observer is not None and label == "D":
            self.store.set_meta_int("observer_reconciliation_required", 1)
            self.observer.reconcile_tip()

        return {
            "label": label,
            "hash": object_hash,
            "mempool_sequence": mempool_sequence,
            "changed": changed,
        }

    def probe_zmq(self, timeout_seconds: int = 10) -> dict[str, Any]:
        """Verify local ZMQ configuration and observe traffic without BTC actions."""
        try:
            import zmq
        except ImportError as exc:
            raise NodeAgentError("pyzmq_not_installed") from exc

        configured = self.rpc.call("getzmqnotifications", [])
        if not isinstance(configured, list):
            raise NodeAgentError("invalid_getzmqnotifications")

        configured_types = {
            str(item.get("type"))
            for item in configured
            if isinstance(item, dict) and item.get("type")
        }
        required = {"pubhashblock", "pubrawtx", "pubsequence"}
        missing = sorted(required - configured_types)
        if missing:
            raise NodeAgentError("missing_required_zmq_notifications:" + ",".join(missing))

        endpoints = {
            "hashblock": os.getenv("BTC_ZMQ_HASHBLOCK", "tcp://127.0.0.1:28332"),
            "rawtx": os.getenv("BTC_ZMQ_RAWTX", "tcp://127.0.0.1:28333"),
            "sequence": os.getenv("BTC_ZMQ_SEQUENCE", "tcp://127.0.0.1:28334"),
        }
        context = zmq.Context.instance()
        sock = context.socket(zmq.SUB)
        try:
            sock.setsockopt(zmq.RCVHWM, 10000)
            for endpoint in endpoints.values():
                parsed = urlparse(endpoint)
                if parsed.scheme != "tcp" or parsed.hostname not in {
                    "127.0.0.1", "::1", "localhost"
                }:
                    raise NodeAgentError("bitcoin_zmq_must_be_loopback")
                sock.connect(endpoint)
            for topic in (b"hashblock", b"rawtx", b"sequence"):
                sock.setsockopt(zmq.SUBSCRIBE, topic)

            poller = zmq.Poller()
            poller.register(sock, zmq.POLLIN)
            deadline = time.time() + max(1, int(timeout_seconds))
            observed: set[str] = set()
            while time.time() < deadline:
                remaining_ms = max(1, int((deadline - time.time()) * 1000))
                events = dict(poller.poll(min(remaining_ms, 1000)))
                if sock not in events:
                    continue
                frames = sock.recv_multipart()
                if len(frames) >= 2:
                    observed.add(frames[0].decode("ascii", errors="replace"))
            return {
                "configured": sorted(configured_types),
                "observed": sorted(observed),
                "timeout_seconds": int(timeout_seconds),
            }
        finally:
            sock.close(0)

    def handle_rawtx(self, raw_tx: bytes) -> int:
        if self.observer is None:
            return 0
        decoded = self.rpc.call("decoderawtransaction", [raw_tx.hex()])
        if not isinstance(decoded, dict):
            raise NodeAgentError("decoderawtransaction_failed")
        return len(self.observer.observe_decoded_transaction(decoded))

    def handle_new_block(self) -> tuple[int, int, str, int]:
        height, block_hash = self.current_tip()
        matched = 0
        if self.observer is not None:
            block = self.rpc.call("getblock", [block_hash, 2])
            if not isinstance(block, dict):
                raise NodeAgentError("getblock_failed")
            matched = len(self.observer.observe_block(block))
            self.observer.reconcile_tip()
            self.try_enqueue_confirmed_deposits()
        sequence = self.store.next_sequence()
        self.adapter.push_tip(
            height=height,
            block_hash=block_hash,
            sequence=sequence,
            status=self.status_snapshot(tip=(height, block_hash)),
        )
        if not self.reconciliation_required():
            self.store.save_checkpoint(height, block_hash, observed_at=int(time.time()))
        else:
            logger.warning(
                "Reconciliation required; block %d observed but checkpoint was not advanced",
                height,
            )
        return matched, height, block_hash, sequence

    def run_zmq(self) -> None:
        try:
            import zmq
        except ImportError as exc:
            raise NodeAgentError("pyzmq_not_installed") from exc

        endpoints = {
            "hashblock": os.getenv("BTC_ZMQ_HASHBLOCK", "tcp://127.0.0.1:28332"),
            "rawtx": os.getenv("BTC_ZMQ_RAWTX", "tcp://127.0.0.1:28333"),
            "sequence": os.getenv("BTC_ZMQ_SEQUENCE", "tcp://127.0.0.1:28334"),
        }
        for endpoint in endpoints.values():
            parsed = urlparse(endpoint)
            if parsed.scheme != "tcp" or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}:
                raise NodeAgentError("bitcoin_zmq_must_be_loopback")

        heartbeat_seconds = max(
            10, int(os.getenv("BTC_ADAPTER_HEARTBEAT_SECONDS", "30"))
        )
        context = zmq.Context.instance()
        sock = context.socket(zmq.SUB)
        sock.setsockopt(zmq.RCVHWM, 10000)
        for endpoint in endpoints.values():
            sock.connect(endpoint)
        for topic in (b"hashblock", b"rawtx", b"sequence"):
            sock.setsockopt(zmq.SUBSCRIBE, topic)

        poller = zmq.Poller()
        poller.register(sock, zmq.POLLIN)
        next_heartbeat = time.time() + heartbeat_seconds

        logger.info("BTC node agent listening on local Bitcoin Core ZMQ")
        while True:
            try:
                events = dict(poller.poll(1000))
                if sock in events:
                    frames = sock.recv_multipart()
                    if len(frames) < 3:
                        self.store.set_meta_int("zmq_gap_detected", 1)
                        self.store.set_meta_int("observer_reconciliation_required", 1)
                        logger.error("Malformed Bitcoin Core ZMQ frame set; reconciliation required")
                    else:
                        topic, body, raw_seq = frames[0], frames[1], frames[2]
                        if self._check_zmq_message_sequence(topic, raw_seq):
                            self.store.set_meta_int("zmq_gap_detected", 1)
                            self.store.set_meta_int("observer_reconciliation_required", 1)
                            logger.error(
                                "Detected lost Bitcoin Core ZMQ message(s) on topic=%s",
                                topic.decode("ascii", errors="replace"),
                            )

                        if topic == b"rawtx":
                            count = self.handle_rawtx(body)
                            if count:
                                logger.info("Observed %d watched BTC output(s)", count)
                        elif topic == b"hashblock":
                            matched, height, _hash, _seq = self.handle_new_block()
                            logger.info(
                                "Reconciled Bitcoin block %d; watched outputs=%d",
                                height, matched,
                            )
                        elif topic == b"sequence":
                            event = self.handle_sequence(body)
                            if event["label"] in ("R", "D") or event["changed"]:
                                logger.info(
                                    "Bitcoin sequence event label=%s changed=%s",
                                    event["label"], event["changed"],
                                )

                if time.time() >= next_heartbeat:
                    height, _hash, sequence = self.publish_heartbeat()
                    delivered = self.deliver_outbox()
                    logger.info(
                        "Bitcoin heartbeat height=%d sequence=%d deposit_acks=%d",
                        height, sequence, delivered,
                    )
                    next_heartbeat = time.time() + heartbeat_seconds
            except (NodeAgentError, BtcObserverError, BtcDepositOutboxError) as exc:
                logger.error("BTC node-agent event failed closed: %s", exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Thronos local Bitcoin node observer")
    parser.add_argument(
        "--once",
        action="store_true",
        help="preflight, recover, and publish one tip/heartbeat; exits 2 when degraded",
    )
    parser.add_argument(
        "--db",
        default=os.getenv("BTC_OBSERVER_DB", "./data/btc_observer.db"),
        help="durable observer SQLite path",
    )
    parser.add_argument(
        "--watch-registry",
        default=os.getenv("BTC_WATCH_REGISTRY", ""),
        help="JSON mapping of watched BTC address -> owner/intention ref",
    )
    parser.add_argument(
        "--probe-zmq",
        nargs="?",
        const=10,
        type=int,
        help="verify configured local ZMQ and observe topics for N seconds (default 10)",
    )
    parser.add_argument(
        "--min-confirmations",
        type=int,
        default=int(os.getenv("BTC_MIN_CONFIRMATIONS", "6")),
        help="minimum Bitcoin confirmations before a deposit is eligible for outbox delivery",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=os.getenv("BTC_NODE_AGENT_LOG_LEVEL", "INFO"),
        format="[BTC_NODE_AGENT] %(asctime)s %(levelname)s %(message)s",
    )
    watch = load_watch_registry(args.watch_registry or None)
    agent = LocalBitcoinNodeAgent(
        db_path=args.db,
        watch_registry=watch,
        minimum_confirmations=args.min_confirmations,
    )
    info = agent.preflight()

    if args.probe_zmq is not None:
        probe = agent.probe_zmq(args.probe_zmq)
        logger.info(
            "ZMQ probe configured=%s observed=%s timeout=%ss",
            ",".join(probe["configured"]),
            ",".join(probe["observed"]) or "none",
            probe["timeout_seconds"],
        )
        return 0

    recovery_error = ""
    try:
        blocks_scanned, recovered_matches = agent.recover_from_checkpoint()
    except (NodeAgentError, BtcObserverError) as exc:
        recovery_error = str(exc)
        if not agent.reconciliation_required():
            raise
        blocks_scanned = agent.last_recovery["blocks_scanned"]
        recovered_matches = agent.last_recovery["matched_outputs"]
        logger.error(
            "BTC observer entered degraded reconciliation-required mode: %s",
            exc,
        )

    queued = agent.try_enqueue_confirmed_deposits()
    if agent.reconciliation_required():
        height, _block_hash, sequence = agent.publish_heartbeat()
    else:
        height, _block_hash, sequence = agent.publish_tip()
    logger.info(
        "Bitcoin node status: chain=%s height=%d pruned=%s sequence=%d watched=%d backfill_blocks=%d backfill_matches=%d outbox_queued=%d delivery_enabled=%s mode=%s checkpoint_lag=%s recovery_error=%s",
        info["chain"], height, info["pruned"], sequence, len(watch),
        blocks_scanned, recovered_matches, queued, agent.delivery_enabled,
        agent.status_snapshot(tip=(height, _block_hash))["mode"],
        agent.status_snapshot(tip=(height, _block_hash))["checkpoint_lag"],
        recovery_error or "none",
    )
    if args.once:
        mode = agent.status_snapshot(tip=(height, _block_hash))["mode"]
        return 2 if mode != "healthy" or recovery_error else 0
    agent.run_zmq()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
