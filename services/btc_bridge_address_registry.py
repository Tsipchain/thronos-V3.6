"""Durable, watch-only BTC bridge address attribution registry.

This module reserves operator-derived mainnet addresses and records exact
txid:vout observations. It never derives keys, signs, broadcasts, settles, or
credits a ledger. A registry row is attribution evidence only; the observer and
the separately reviewed accounting boundary remain authoritative.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import sqlite3
import time
from typing import Callable

from services.btc_bridge_deposit_intent import is_valid_mainnet_address


NETWORK = "main"
MIN_CONFIRMATIONS = 6
ALLOCATED = "reserved"
EXPIRED = "expired"
QUARANTINED = "quarantined"
OBSERVED = "observed"
CONFIRMING = "confirming"
CONFIRMED = "confirmed"

_DESCRIPTOR_FINGERPRINT = re.compile(r"^[0-9a-fA-F]{8}$")
_HASH256 = re.compile(r"^[0-9a-fA-F]{64}$")
_SCRIPT_HEX = re.compile(r"^[0-9a-fA-F]+$")


class BtcBridgeAddressRegistryError(RuntimeError):
    """Raised when address attribution cannot be proven safely."""


@dataclass(frozen=True)
class AddressAllocation:
    allocation_id: str
    intent_id: str
    recipient: str
    network: str
    address: str
    script_pubkey: str
    descriptor_fingerprint: str
    derivation_index: int
    config_version: str
    created_at: int
    expires_at: int
    state: str


@dataclass(frozen=True)
class OutputObservation:
    network: str
    txid: str
    vout: int
    allocation_id: str
    amount_sats: int
    script_pubkey: str
    confirmations: int
    block_hash: str | None
    block_height: int | None
    state: str
    observed_at: int


def _text(value: object, error: str, limit: int = 256) -> str:
    result = str(value or "").strip()
    if not result or len(result) > limit:
        raise BtcBridgeAddressRegistryError(error)
    return result


def _hash256(value: object, error: str) -> str:
    result = _text(value, error, 64).lower()
    if not _HASH256.fullmatch(result):
        raise BtcBridgeAddressRegistryError(error)
    return result


def _positive_int(value: object, error: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise BtcBridgeAddressRegistryError(error)
    return int(value)


def _nonnegative_int(value: object, error: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BtcBridgeAddressRegistryError(error)
    return int(value)


def _fingerprint(value: object) -> str:
    result = _text(value, "descriptor_fingerprint_invalid", 8).lower()
    if not _DESCRIPTOR_FINGERPRINT.fullmatch(result):
        raise BtcBridgeAddressRegistryError("descriptor_fingerprint_invalid")
    return result


def _script_pubkey(value: object) -> str:
    result = _text(value, "script_pubkey_invalid", 20000).lower()
    if len(result) % 2 or not _SCRIPT_HEX.fullmatch(result):
        raise BtcBridgeAddressRegistryError("script_pubkey_invalid")
    return result


def _canonical_address(value: object) -> str:
    result = _text(value, "btc_address_invalid", 128)
    if not is_valid_mainnet_address(result):
        raise BtcBridgeAddressRegistryError("btc_address_invalid")
    return result.lower() if result.lower().startswith("bc1") else result


def _allocation_from_row(row: sqlite3.Row) -> AddressAllocation:
    return AddressAllocation(
        allocation_id=str(row["allocation_id"]),
        intent_id=str(row["intent_id"]),
        recipient=str(row["recipient"]),
        network=str(row["network"]),
        address=str(row["address"]),
        script_pubkey=str(row["script_pubkey"]),
        descriptor_fingerprint=str(row["descriptor_fingerprint"]),
        derivation_index=int(row["derivation_index"]),
        config_version=str(row["config_version"]),
        created_at=int(row["created_at"]),
        expires_at=int(row["expires_at"]),
        state=str(row["state"]),
    )


def _observation_from_row(row: sqlite3.Row) -> OutputObservation:
    return OutputObservation(
        network=str(row["network"]),
        txid=str(row["txid"]),
        vout=int(row["vout"]),
        allocation_id=str(row["allocation_id"]),
        amount_sats=int(row["amount_sats"]),
        script_pubkey=str(row["script_pubkey"]),
        confirmations=int(row["confirmations"]),
        block_hash=str(row["block_hash"]) if row["block_hash"] else None,
        block_height=(
            int(row["block_height"]) if row["block_height"] is not None else None
        ),
        state=str(row["state"]),
        observed_at=int(row["observed_at"]),
    )


class BtcBridgeAddressRegistry:
    """SQLite-backed address and txid:vout registry with fail-closed writes."""

    def __init__(
        self,
        db_path: str,
        *,
        descriptor_fingerprint: str,
        config_version: str,
        network: str = NETWORK,
        minimum_confirmations: int = MIN_CONFIRMATIONS,
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        if network != NETWORK:
            raise BtcBridgeAddressRegistryError("bridge_network_not_mainnet")
        if minimum_confirmations < MIN_CONFIRMATIONS:
            raise BtcBridgeAddressRegistryError(
                "bridge_confirmations_below_minimum"
            )
        self.db_path = _text(db_path, "registry_db_path_invalid", 4096)
        self.network = network
        self.descriptor_fingerprint = _fingerprint(descriptor_fingerprint)
        self.config_version = _text(config_version, "config_version_missing", 128)
        self.minimum_confirmations = int(minimum_confirmations)
        self.now_fn = now_fn or (lambda: int(time.time()))
        self._init_db()
        self._bind_registry()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        return con

    def _init_db(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS btc_bridge_registry_binding (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    network TEXT NOT NULL,
                    descriptor_fingerprint TEXT NOT NULL,
                    config_version TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS btc_bridge_address_allocations (
                    allocation_id TEXT PRIMARY KEY,
                    intent_id TEXT NOT NULL UNIQUE,
                    recipient TEXT NOT NULL,
                    network TEXT NOT NULL,
                    address TEXT NOT NULL,
                    script_pubkey TEXT NOT NULL,
                    descriptor_fingerprint TEXT NOT NULL,
                    derivation_index INTEGER NOT NULL,
                    config_version TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    state TEXT NOT NULL CHECK (
                        state IN ('reserved', 'expired', 'quarantined')
                    ),
                    UNIQUE(network, address),
                    UNIQUE(network, descriptor_fingerprint, derivation_index)
                );

                CREATE TABLE IF NOT EXISTS btc_bridge_output_observations (
                    network TEXT NOT NULL,
                    txid TEXT NOT NULL,
                    vout INTEGER NOT NULL,
                    allocation_id TEXT NOT NULL,
                    amount_sats INTEGER NOT NULL,
                    script_pubkey TEXT NOT NULL,
                    confirmations INTEGER NOT NULL,
                    block_hash TEXT,
                    block_height INTEGER,
                    state TEXT NOT NULL CHECK (
                        state IN ('observed', 'confirming', 'confirmed', 'quarantined')
                    ),
                    observed_at INTEGER NOT NULL,
                    PRIMARY KEY(network, txid, vout),
                    FOREIGN KEY(allocation_id)
                        REFERENCES btc_bridge_address_allocations(allocation_id)
                );

                CREATE INDEX IF NOT EXISTS idx_btc_bridge_allocations_address
                    ON btc_bridge_address_allocations(network, address);

                CREATE INDEX IF NOT EXISTS idx_btc_bridge_observations_allocation
                    ON btc_bridge_output_observations(allocation_id);
                """
            )

    def _bind_registry(self) -> None:
        now = int(self.now_fn())
        with self._connect() as con:
            row = con.execute(
                """
                SELECT network, descriptor_fingerprint, config_version
                FROM btc_bridge_registry_binding
                WHERE singleton=1
                """
            ).fetchone()
            if row:
                if (
                    str(row["network"]) != self.network
                    or str(row["descriptor_fingerprint"]).lower()
                    != self.descriptor_fingerprint
                    or str(row["config_version"]) != self.config_version
                ):
                    raise BtcBridgeAddressRegistryError(
                        "bridge_registry_binding_mismatch"
                    )
                return
            con.execute(
                """
                INSERT INTO btc_bridge_registry_binding
                    (singleton, network, descriptor_fingerprint, config_version, created_at)
                VALUES (1, ?, ?, ?, ?)
                """,
                (
                    self.network,
                    self.descriptor_fingerprint,
                    self.config_version,
                    now,
                ),
            )

    def reserve_address(
        self,
        *,
        intent_id: str,
        recipient: str,
        address: str,
        script_pubkey: str,
        derivation_index: int,
        expires_at: int,
        created_at: int | None = None,
    ) -> AddressAllocation:
        """Atomically persist an operator-derived unique address reservation.

        The address and script must have been derived by the approved watch-only
        descriptor workflow before this method is called. This method does not
        derive or sign anything.
        """
        intent_id = _text(intent_id, "intent_id_invalid", 256)
        recipient = _text(recipient, "recipient_invalid", 256)
        address = _canonical_address(address)
        script_pubkey = _script_pubkey(script_pubkey)
        derivation_index = _nonnegative_int(
            derivation_index, "derivation_index_invalid"
        )
        now = int(self.now_fn()) if created_at is None else int(created_at)
        expires_at = _positive_int(expires_at, "expires_at_invalid")
        if expires_at <= now:
            raise BtcBridgeAddressRegistryError("allocation_expired")
        if address == "":
            raise BtcBridgeAddressRegistryError("btc_address_invalid")

        allocation_id = hashlib.sha256(
            (
                f"{self.network}:{intent_id}:{self.descriptor_fingerprint}:"
                f"{derivation_index}:{address}"
            ).encode("utf-8")
        ).hexdigest()

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            existing = con.execute(
                """
                SELECT * FROM btc_bridge_address_allocations
                WHERE intent_id=?
                """,
                (intent_id,),
            ).fetchone()
            if existing:
                candidate = _allocation_from_row(existing)
                if (
                    candidate.recipient == recipient
                    and candidate.address == address
                    and candidate.script_pubkey == script_pubkey
                    and candidate.derivation_index == derivation_index
                    and candidate.expires_at == expires_at
                ):
                    return candidate
                raise BtcBridgeAddressRegistryError("allocation_conflict")

            try:
                con.execute(
                    """
                    INSERT INTO btc_bridge_address_allocations
                        (allocation_id, intent_id, recipient, network, address,
                         script_pubkey, descriptor_fingerprint, derivation_index,
                         config_version, created_at, expires_at, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        allocation_id,
                        intent_id,
                        recipient,
                        self.network,
                        address,
                        script_pubkey,
                        self.descriptor_fingerprint,
                        derivation_index,
                        self.config_version,
                        now,
                        expires_at,
                        ALLOCATED,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise BtcBridgeAddressRegistryError(
                    "address_or_derivation_index_already_allocated"
                ) from exc
            row = con.execute(
                """
                SELECT * FROM btc_bridge_address_allocations
                WHERE allocation_id=?
                """,
                (allocation_id,),
            ).fetchone()
            if row is None:
                raise BtcBridgeAddressRegistryError("allocation_persist_failed")
            return _allocation_from_row(row)

    def get_by_intent(self, intent_id: str) -> AddressAllocation | None:
        intent_id = _text(intent_id, "intent_id_invalid", 256)
        with self._connect() as con:
            row = con.execute(
                """
                SELECT * FROM btc_bridge_address_allocations
                WHERE intent_id=?
                """,
                (intent_id,),
            ).fetchone()
        return _allocation_from_row(row) if row else None

    def get_by_address(self, address: str) -> AddressAllocation | None:
        address = _canonical_address(address)
        with self._connect() as con:
            row = con.execute(
                """
                SELECT * FROM btc_bridge_address_allocations
                WHERE network=? AND address=?
                """,
                (self.network, address),
            ).fetchone()
        return _allocation_from_row(row) if row else None

    def expire_allocations(self, *, now: int | None = None) -> int:
        now = int(self.now_fn()) if now is None else int(now)
        with self._connect() as con:
            cur = con.execute(
                """
                UPDATE btc_bridge_address_allocations
                SET state=?
                WHERE state=? AND expires_at<=?
                """,
                (EXPIRED, ALLOCATED, now),
            )
            return int(cur.rowcount)

    def attribute_output(
        self,
        *,
        txid: str,
        vout: int,
        address: str,
        script_pubkey: str,
        amount_sats: int,
        confirmations: int,
        block_hash: str | None = None,
        block_height: int | None = None,
        observed_at: int | None = None,
    ) -> OutputObservation:
        """Record one exact output; never settles or credits it."""
        txid = _hash256(txid, "txid_invalid")
        vout = _nonnegative_int(vout, "vout_invalid")
        address = _canonical_address(address)
        script_pubkey = _script_pubkey(script_pubkey)
        amount_sats = _positive_int(amount_sats, "amount_sats_invalid")
        confirmations = _nonnegative_int(confirmations, "confirmations_invalid")
        if block_hash is not None:
            block_hash = _hash256(block_hash, "block_hash_invalid")
        if block_height is not None:
            block_height = _nonnegative_int(block_height, "block_height_invalid")
        if (block_hash is None) != (block_height is None):
            raise BtcBridgeAddressRegistryError("block_identity_incomplete")
        observed_at = int(self.now_fn()) if observed_at is None else int(observed_at)

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            allocation_row = con.execute(
                """
                SELECT * FROM btc_bridge_address_allocations
                WHERE network=? AND address=?
                """,
                (self.network, address),
            ).fetchone()
            if allocation_row is None:
                raise BtcBridgeAddressRegistryError(
                    "address_not_allocated_to_bridge"
                )
            allocation = _allocation_from_row(allocation_row)
            if script_pubkey != allocation.script_pubkey:
                raise BtcBridgeAddressRegistryError("script_pubkey_mismatch")

            existing = con.execute(
                """
                SELECT * FROM btc_bridge_output_observations
                WHERE network=? AND txid=? AND vout=?
                """,
                (self.network, txid, vout),
            ).fetchone()
            if existing:
                current = _observation_from_row(existing)
                if (
                    current.allocation_id != allocation.allocation_id
                    or current.amount_sats != amount_sats
                    or current.script_pubkey != script_pubkey
                ):
                    raise BtcBridgeAddressRegistryError("observation_conflict")
                if current.state == QUARANTINED:
                    return current
                if (
                    current.block_hash
                    and block_hash
                    and current.block_hash != block_hash
                ):
                    raise BtcBridgeAddressRegistryError("observation_block_conflict")
                next_confirmations = max(current.confirmations, confirmations)
                next_block_hash = current.block_hash or block_hash
                next_block_height = (
                    current.block_height
                    if current.block_height is not None
                    else block_height
                )
                next_state = (
                    CONFIRMED
                    if next_confirmations >= self.minimum_confirmations
                    else CONFIRMING
                    if next_confirmations > 0
                    else OBSERVED
                )
                con.execute(
                    """
                    UPDATE btc_bridge_output_observations
                    SET confirmations=?, block_hash=?, block_height=?,
                        state=?, observed_at=?
                    WHERE network=? AND txid=? AND vout=?
                    """,
                    (
                        next_confirmations,
                        next_block_hash,
                        next_block_height,
                        next_state,
                        observed_at,
                        self.network,
                        txid,
                        vout,
                    ),
                )
                row = con.execute(
                    """
                    SELECT * FROM btc_bridge_output_observations
                    WHERE network=? AND txid=? AND vout=?
                    """,
                    (self.network, txid, vout),
                ).fetchone()
                return _observation_from_row(row)

            state = QUARANTINED if allocation.state == EXPIRED else (
                CONFIRMED
                if confirmations >= self.minimum_confirmations
                else CONFIRMING
                if confirmations > 0
                else OBSERVED
            )
            con.execute(
                """
                INSERT INTO btc_bridge_output_observations
                    (network, txid, vout, allocation_id, amount_sats,
                     script_pubkey, confirmations, block_hash, block_height,
                     state, observed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.network,
                    txid,
                    vout,
                    allocation.allocation_id,
                    amount_sats,
                    script_pubkey,
                    confirmations,
                    block_hash,
                    block_height,
                    state,
                    observed_at,
                ),
            )
            row = con.execute(
                """
                SELECT * FROM btc_bridge_output_observations
                WHERE network=? AND txid=? AND vout=?
                """,
                (self.network, txid, vout),
            ).fetchone()
            if row is None:
                raise BtcBridgeAddressRegistryError("observation_persist_failed")
            return _observation_from_row(row)

    def mark_reorged(self, *, txid: str, vout: int) -> OutputObservation:
        txid = _hash256(txid, "txid_invalid")
        vout = _nonnegative_int(vout, "vout_invalid")
        with self._connect() as con:
            cur = con.execute(
                """
                UPDATE btc_bridge_output_observations
                SET state=?, block_hash=NULL, block_height=NULL
                WHERE network=? AND txid=? AND vout=?
                """,
                (QUARANTINED, self.network, txid, vout),
            )
            if cur.rowcount != 1:
                raise BtcBridgeAddressRegistryError("observation_not_found")
            row = con.execute(
                """
                SELECT * FROM btc_bridge_output_observations
                WHERE network=? AND txid=? AND vout=?
                """,
                (self.network, txid, vout),
            ).fetchone()
            if row is None:
                raise BtcBridgeAddressRegistryError("observation_not_found")
            return _observation_from_row(row)

    def counts(self) -> dict[str, int]:
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT state, COUNT(*) AS count
                FROM btc_bridge_output_observations
                GROUP BY state
                """
            ).fetchall()
        return {str(row["state"]): int(row["count"]) for row in rows}
