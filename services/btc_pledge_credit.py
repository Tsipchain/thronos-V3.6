"""Canonical, transactional BTC pledge credit boundary.

The legacy BTC pledge watcher is an observation/transport client.  This module
is the only place in the active server that may turn a canonical BTC outpoint
into a THR balance credit.  The balance mutation and the outpoint idempotency
record live in the same SQLite transaction; JSON files and the chain log are
projections and never grant credit by themselves.

This module deliberately does not validate Bitcoin confirmations or reorgs.
Those facts belong to the canonical observer.  A caller must present an
already-observed, confirmed outpoint and must keep the observer's reconciliation
gate closed when its evidence is not canonical.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping


HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAINNET_GENESIS_HASH = "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f"
SCHEMA_VERSION = 1
LEDGER_TYPE = "thr"
DEPOSIT_PURPOSE = "pledge"


class CreditBoundaryError(ValueError):
    """Base class for fail-closed canonical credit errors."""


class CreditConflict(CreditBoundaryError):
    """The same canonical outpoint was presented with different terms."""


class CreditStoreUnavailable(CreditBoundaryError):
    """The authoritative transactional store is unavailable or disabled."""


@dataclass(frozen=True)
class CanonicalPledge:
    network: str
    genesis_hash: str
    txid: str
    vout: int
    deposit_purpose: str
    btc_amount_sats: int
    btc_amount: str
    thr_address: str
    btc_address: str
    thr_amount_micro: int
    thr_amount: str

    @property
    def outpoint(self) -> str:
        return f"{self.txid}:{self.vout}"

    @property
    def identity_key(self) -> str:
        return "|".join(
            [self.network, self.genesis_hash, self.txid, str(self.vout)]
        )


@dataclass(frozen=True)
class CreditResult:
    event_id: str
    chain_tx_id: str
    status: str
    idempotent_replay: bool
    new_balance: float
    projection_pending: bool
    outpoint: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "idempotency_key": self.event_id,
            "chain_tx_id": self.chain_tx_id,
            "tx_id": self.chain_tx_id,
            "status": self.status,
            "idempotent_replay": self.idempotent_replay,
            "new_balance": self.new_balance,
            "projection_pending": self.projection_pending,
            "outpoint": self.outpoint,
        }


def _decimal_units(value: Any, *, scale: int, field: str) -> tuple[int, str]:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise CreditBoundaryError(f"invalid_{field}") from exc
    if not dec.is_finite() or dec <= 0:
        raise CreditBoundaryError(f"invalid_{field}")
    scaled = dec * scale
    if scaled != scaled.to_integral_value():
        raise CreditBoundaryError(f"{field}_below_precision")
    units = int(scaled)
    places = 8 if scale == 100_000_000 else 6
    return units, f"{dec:.{places}f}"


def canonicalize_request(data: Mapping[str, Any], *, default_network: str = "mainnet") -> CanonicalPledge:
    """Validate and canonicalize an endpoint request without side effects."""

    network = str(data.get("network") or default_network).strip().lower()
    if not network or len(network) > 32 or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", network):
        raise CreditBoundaryError("invalid_network")

    genesis_hash = str(data.get("genesis_hash") or "").strip().lower()
    if not HEX64.fullmatch(genesis_hash):
        raise CreditBoundaryError("invalid_genesis_hash")

    txid = str(data.get("btc_txid") or data.get("txid") or "").strip().lower()
    if not HEX64.fullmatch(txid):
        raise CreditBoundaryError("invalid_btc_txid")

    raw_vout = data.get("vout", data.get("deposit_vout"))
    if isinstance(raw_vout, bool) or raw_vout is None:
        raise CreditBoundaryError("canonical_outpoint_required")
    try:
        vout = int(raw_vout)
    except (TypeError, ValueError) as exc:
        raise CreditBoundaryError("invalid_vout") from exc
    if vout < 0 or vout > 0xFFFFFFFF or str(vout) != str(raw_vout).strip():
        raise CreditBoundaryError("invalid_vout")

    purpose = str(data.get("deposit_purpose") or DEPOSIT_PURPOSE).strip().lower()
    if not purpose or len(purpose) > 32 or not re.fullmatch(r"[a-z][a-z0-9._-]*", purpose):
        raise CreditBoundaryError("invalid_deposit_purpose")

    thr_address = str(data.get("thr_address") or "").strip()
    btc_address = str(data.get("btc_address") or "").strip()
    if not thr_address or not btc_address:
        raise CreditBoundaryError("missing_recipient")

    btc_sats, btc_text = _decimal_units(
        data.get("btc_amount", 0), scale=100_000_000, field="btc_amount"
    )
    thr_micro, thr_text = _decimal_units(
        data.get("thr_amount", 0), scale=1_000_000, field="thr_amount"
    )

    supplied_btc_sats = data.get("btc_amount_sats")
    if supplied_btc_sats is not None:
        try:
            if int(supplied_btc_sats) != btc_sats:
                raise CreditBoundaryError("btc_amount_mismatch")
        except (TypeError, ValueError) as exc:
            raise CreditBoundaryError("invalid_btc_amount_sats") from exc

    supplied_thr_micro = data.get("thr_amount_micro")
    if supplied_thr_micro is not None:
        try:
            if int(supplied_thr_micro) != thr_micro:
                raise CreditBoundaryError("thr_amount_mismatch")
        except (TypeError, ValueError) as exc:
            raise CreditBoundaryError("invalid_thr_amount_micro") from exc

    return CanonicalPledge(
        network=network,
        genesis_hash=genesis_hash,
        txid=txid,
        vout=vout,
        deposit_purpose=purpose,
        btc_amount_sats=btc_sats,
        btc_amount=btc_text,
        thr_address=thr_address,
        btc_address=btc_address,
        thr_amount_micro=thr_micro,
        thr_amount=thr_text,
    )


def _fingerprint(pledge: CanonicalPledge) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "network": pledge.network,
        "genesis_hash": pledge.genesis_hash,
        "txid": pledge.txid,
        "vout": pledge.vout,
        "deposit_purpose": pledge.deposit_purpose,
        "btc_amount_sats": pledge.btc_amount_sats,
        "btc_address": pledge.btc_address,
        "thr_address": pledge.thr_address,
        "thr_amount_micro": pledge.thr_amount_micro,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def canonical_event_id(pledge: CanonicalPledge) -> str:
    digest = hashlib.sha256(pledge.identity_key.encode("ascii")).hexdigest()
    return f"btc-pledge-v{SCHEMA_VERSION}-{digest}"


def default_ledger_db_path() -> str:
    explicit = os.getenv("LEDGER_DB_FILE")
    if explicit:
        return explicit
    data_dir = os.getenv("MUSIC_VOLUME") or os.getenv("DATA_DIR") or os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
    return os.path.join(data_dir, "ledger.sqlite3")


class BtcPledgeCreditStore:
    """Authoritative SQLite credit store for canonical BTC pledge outpoints."""

    def __init__(
        self,
        db_path: str | None = None,
        *,
        enabled: bool = True,
        clock: Callable[[], int] | None = None,
        before_commit_hook: Callable[[], None] | None = None,
        after_commit_hook: Callable[[], None] | None = None,
    ) -> None:
        self.db_path = db_path or default_ledger_db_path()
        self.enabled = enabled
        self.clock = clock or (lambda: int(time.time()))
        self.before_commit_hook = before_commit_hook
        self.after_commit_hook = after_commit_hook
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        if not self.enabled:
            raise CreditStoreUnavailable("canonical_credit_store_disabled")
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def initialize(self) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS balances (
                    ledger_type TEXT NOT NULL,
                    address TEXT NOT NULL,
                    balance REAL NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (ledger_type, address)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS event_index (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    height INTEGER,
                    timestamp TEXT NOT NULL,
                    from_address TEXT,
                    to_address TEXT,
                    amount REAL,
                    asset_symbol TEXT,
                    metadata TEXT,
                    indexed_at INTEGER NOT NULL,
                    UNIQUE(event_type, event_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS btc_pledge_credit_events (
                    event_id TEXT PRIMARY KEY,
                    schema_version INTEGER NOT NULL,
                    identity_key TEXT NOT NULL UNIQUE,
                    network TEXT NOT NULL,
                    genesis_hash TEXT NOT NULL,
                    btc_txid TEXT NOT NULL,
                    vout INTEGER NOT NULL,
                    deposit_purpose TEXT NOT NULL,
                    btc_amount_sats INTEGER NOT NULL,
                    btc_amount TEXT NOT NULL,
                    btc_address TEXT NOT NULL,
                    thr_address TEXT NOT NULL,
                    thr_amount_micro INTEGER NOT NULL,
                    thr_amount TEXT NOT NULL,
                    status TEXT NOT NULL,
                    balance_before REAL,
                    balance_after REAL,
                    chain_tx_id TEXT NOT NULL,
                    request_fingerprint TEXT NOT NULL,
                    projection_state TEXT NOT NULL DEFAULT 'pending',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(network, genesis_hash, btc_txid, vout)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_btc_pledge_txid ON btc_pledge_credit_events(btc_txid)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_btc_pledge_recipient ON btc_pledge_credit_events(thr_address)")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _row_matches(row: sqlite3.Row, pledge: CanonicalPledge) -> bool:
        return all(
            [
                row["deposit_purpose"] == pledge.deposit_purpose,
                row["btc_amount_sats"] == pledge.btc_amount_sats,
                row["btc_address"] == pledge.btc_address,
                row["thr_address"] == pledge.thr_address,
                row["thr_amount_micro"] == pledge.thr_amount_micro,
            ]
        )

    def credit(self, data: Mapping[str, Any]) -> CreditResult:
        pledge = data if isinstance(data, CanonicalPledge) else canonicalize_request(data)
        if not isinstance(pledge, CanonicalPledge):
            raise CreditBoundaryError("invalid_canonical_pledge")

        event_id = canonical_event_id(pledge)
        chain_tx_id = f"BTC_PLEDGE-{hashlib.sha256(event_id.encode()).hexdigest()[:32]}"
        fingerprint = _fingerprint(pledge)
        now = int(self.clock())
        conn = self._connect()
        committed = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM btc_pledge_credit_events WHERE identity_key = ?",
                (pledge.identity_key,),
            ).fetchone()
            if row:
                if not self._row_matches(row, pledge):
                    raise CreditConflict("conflicting_btc_pledge_outpoint")
                conn.commit()
                committed = True
                result = CreditResult(
                    event_id=row["event_id"],
                    chain_tx_id=row["chain_tx_id"],
                    status="replayed",
                    idempotent_replay=True,
                    new_balance=float(row["balance_after"] or 0.0),
                    projection_pending=row["projection_state"] != "complete",
                    outpoint=pledge.outpoint,
                )
                if self.after_commit_hook:
                    self.after_commit_hook()
                return result

            if pledge.deposit_purpose != DEPOSIT_PURPOSE:
                raise CreditBoundaryError("unsupported_deposit_purpose")

            balance_row = conn.execute(
                "SELECT balance FROM balances WHERE ledger_type = ? AND address = ?",
                (LEDGER_TYPE, pledge.thr_address),
            ).fetchone()
            before = float(balance_row["balance"] if balance_row else 0.0)
            after = round(before + (pledge.thr_amount_micro / 1_000_000), 6)
            conn.execute(
                """
                INSERT INTO btc_pledge_credit_events (
                    event_id, schema_version, identity_key, network, genesis_hash,
                    btc_txid, vout, deposit_purpose, btc_amount_sats, btc_amount,
                    btc_address, thr_address, thr_amount_micro, thr_amount, status,
                    balance_before, balance_after, chain_tx_id, request_fingerprint,
                    projection_state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'credited', ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    event_id,
                    SCHEMA_VERSION,
                    pledge.identity_key,
                    pledge.network,
                    pledge.genesis_hash,
                    pledge.txid,
                    pledge.vout,
                    pledge.deposit_purpose,
                    pledge.btc_amount_sats,
                    pledge.btc_amount,
                    pledge.btc_address,
                    pledge.thr_address,
                    pledge.thr_amount_micro,
                    pledge.thr_amount,
                    before,
                    after,
                    chain_tx_id,
                    fingerprint,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO balances (ledger_type, address, balance, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ledger_type, address) DO UPDATE SET
                    balance = excluded.balance,
                    updated_at = excluded.updated_at
                """,
                (LEDGER_TYPE, pledge.thr_address, after, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO event_index (
                    event_type, event_id, timestamp, from_address, to_address,
                    amount, asset_symbol, metadata, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "btc_pledge",
                    event_id,
                    str(now),
                    pledge.btc_address,
                    pledge.thr_address,
                    pledge.thr_amount_micro / 1_000_000,
                    "THR",
                    json.dumps(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "network": pledge.network,
                            "genesis_hash": pledge.genesis_hash,
                            "btc_txid": pledge.txid,
                            "vout": pledge.vout,
                            "btc_amount_sats": pledge.btc_amount_sats,
                            "deposit_purpose": pledge.deposit_purpose,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    now,
                ),
            )
            if self.before_commit_hook:
                self.before_commit_hook()
            conn.commit()
            committed = True
            result = CreditResult(
                event_id=event_id,
                chain_tx_id=chain_tx_id,
                status="credited",
                idempotent_replay=False,
                new_balance=after,
                projection_pending=True,
                outpoint=pledge.outpoint,
            )
            if self.after_commit_hook:
                self.after_commit_hook()
            return result
        except Exception:
            if not committed:
                conn.rollback()
            raise
        finally:
            conn.close()

    def mark_projection_complete(self, event_id: str) -> None:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE btc_pledge_credit_events SET projection_state = 'complete', updated_at = ? WHERE event_id = ?",
                (int(self.clock()), event_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def balance(self, thr_address: str) -> float:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT balance FROM balances WHERE ledger_type = ? AND address = ?",
                (LEDGER_TYPE, thr_address),
            ).fetchone()
            return float(row["balance"] if row else 0.0)
        finally:
            conn.close()

    def event(self, event_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM btc_pledge_credit_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


__all__ = [
    "BtcPledgeCreditStore",
    "CanonicalPledge",
    "CreditBoundaryError",
    "CreditConflict",
    "CreditResult",
    "CreditStoreUnavailable",
    "MAINNET_GENESIS_HASH",
    "canonical_event_id",
    "canonicalize_request",
]
