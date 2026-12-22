"""Pythia THR → THC Earn Funding Bridge.

Locks THR from the Pythia treasury address into a designated pool and
mints equivalent THC into the earn_ad_treasury at a configurable exchange
rate.  Every funding operation is idempotent (keyed on funding_ref) and
produces an immutable audit receipt.

Flow:
  1. Pythia THR wallet  →  debit_thr_balance()  →  THR leaves treasury
  2. THR credited to earn-reward pool via credit_pythia_pool()
  3. THC minted at PYTHIA_THR_TO_THC_RATE into earn_ad_treasury
  4. Receipt stored with full provenance

This module never signs, sends BTC, or touches provider-earned THC.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any

_THC_SCALE = Decimal("0.000001")
_DEFAULT_THR_TO_THC_RATE = Decimal("1000")  # 1 THR = 1000 THC default
_MAX_SINGLE_FUNDING = Decimal("10000")  # safety cap per operation
_MIN_FUNDING = Decimal("0.001")


def _rate() -> Decimal:
    raw = os.getenv("PYTHIA_THR_TO_THC_RATE", "").strip()
    if raw:
        try:
            r = Decimal(raw)
            if r.is_finite() and r > 0:
                return r
        except InvalidOperation:
            pass
    return _DEFAULT_THR_TO_THC_RATE


def _digest(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=True).encode("ascii")
    ).hexdigest()


class FundingError(ValueError):
    pass


# ── Schema ──────────────────────────────────────────────────────────────

_TABLES = [
    """CREATE TABLE IF NOT EXISTS pythia_earn_funding (
        funding_id    TEXT PRIMARY KEY,
        funding_ref   TEXT NOT NULL UNIQUE,
        pythia_addr   TEXT NOT NULL,
        thr_amount    TEXT NOT NULL,
        thc_minted    TEXT NOT NULL,
        exchange_rate TEXT NOT NULL,
        pool_id       TEXT NOT NULL,
        thr_tx_id     TEXT NOT NULL,
        pool_event_id TEXT NOT NULL,
        treasury_entry_id TEXT NOT NULL,
        receipt_sha256 TEXT NOT NULL,
        created_at    INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS pythia_earn_distributions (
        dist_id       TEXT PRIMARY KEY,
        dist_ref      TEXT NOT NULL UNIQUE,
        earn_user_id  TEXT NOT NULL,
        thc_amount    TEXT NOT NULL,
        reason        TEXT NOT NULL,
        source_funding_id TEXT,
        treasury_debit_id TEXT NOT NULL,
        receipt_sha256 TEXT NOT NULL,
        created_at    INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS pythia_btc_inflow_log (
        log_id        TEXT PRIMARY KEY,
        block_height  INTEGER,
        tip_hash      TEXT,
        source        TEXT NOT NULL,
        raw_json      TEXT NOT NULL,
        recorded_at   INTEGER NOT NULL
    )""",
]

_schema_initialized: set[str] = set()


def ensure_schema(db_path: str) -> None:
    """Create tables if needed, using a dedicated connection (outside _tx)."""
    if db_path in _schema_initialized:
        return
    con = sqlite3.connect(db_path, timeout=15)
    try:
        for ddl in _TABLES:
            con.execute(ddl)
        con.commit()
    finally:
        con.close()
    _schema_initialized.add(db_path)


# ── THR → THC Funding ───────────────────────────────────────────────────

def _thr_ledger():
    """Lazy import of thr_ledger to avoid circular imports."""
    import services.thr_ledger as m
    return m


def fund_earn_treasury(
    store,  # EarnAccountStore instance (for treasury credit)
    pythia_address: str,
    thr_amount: str | Decimal,
    *,
    funding_ref: str | None = None,
    pool_id: str = "bsc-usdt",
    operator: str = "admin",
) -> dict[str, Any]:
    """Lock THR from Pythia and mint THC into earn treasury.

    Returns receipt dict on success.  Raises FundingError on failure.
    Idempotent on funding_ref.
    """
    ledger = _thr_ledger()

    amount = _validate_amount(thr_amount)
    rate = _rate()
    thc_to_mint = (amount * rate).quantize(_THC_SCALE, rounding=ROUND_DOWN)

    if thc_to_mint <= 0:
        raise FundingError("thc_mint_amount_zero")

    ref = funding_ref or f"pyf_{int(time.time())}_{secrets.token_hex(6)}"
    funding_id = "pyf_" + secrets.token_hex(10)
    now = int(time.time())

    # Check balance before debit
    balance = ledger.get_thr_balance(pythia_address)
    if balance < float(amount) + 0.001:
        raise FundingError("insufficient_pythia_thr_balance")

    # Idempotency check
    ensure_schema(store.db_path)
    with store._tx() as con:
        existing = con.execute(
            "SELECT * FROM pythia_earn_funding WHERE funding_ref = ?",
            (ref,),
        ).fetchone()
        if existing:
            return {
                "funding_id": existing["funding_id"],
                "funding_ref": ref,
                "idempotent": True,
                "thr_amount": existing["thr_amount"],
                "thc_minted": existing["thc_minted"],
                "exchange_rate": existing["exchange_rate"],
            }

    # Step 1: Debit THR from Pythia treasury
    pool_vault = os.getenv("PYTHIA_EARN_POOL_VAULT", pythia_address)
    try:
        thr_tx = ledger.debit_thr_balance(
            from_address=pythia_address,
            to_address=pool_vault,
            amount=float(amount),
            source="pythia_earn_funding",
        )
    except ValueError as exc:
        raise FundingError(f"thr_debit_failed: {exc}") from exc

    # Step 2: Credit THR to pool
    try:
        pool_result = ledger.credit_pythia_pool(
            pool_id=pool_id,
            address=pythia_address,
            amount=float(amount),
            source="pythia_earn_funding",
        )
    except ValueError as exc:
        raise FundingError(f"pool_credit_failed: {exc}") from exc

    # Step 3: Mint THC into earn_ad_treasury
    with store._tx() as con:
        # Double-check idempotency inside the transaction
        existing = con.execute(
            "SELECT funding_id FROM pythia_earn_funding WHERE funding_ref = ?",
            (ref,),
        ).fetchone()
        if existing:
            return {"funding_id": existing["funding_id"], "funding_ref": ref, "idempotent": True}

        treasury_entry_id = store._treasury_credit_in_tx(
            con, thc_to_mint,
            source_type="pythia_thr_conversion",
            source_ref=funding_id,
            note=f"{amount} THR @ {rate} THR/THC by {operator}",
        )

        receipt = {
            "funding_id": funding_id,
            "funding_ref": ref,
            "pythia_addr": pythia_address,
            "thr_amount": str(amount),
            "thc_minted": str(thc_to_mint),
            "exchange_rate": str(rate),
            "pool_id": pool_id,
            "thr_tx_id": thr_tx["tx_id"],
            "pool_event_id": pool_result["pool_event_id"],
            "treasury_entry_id": treasury_entry_id,
            "operator": operator,
            "created_at": now,
        }
        receipt_sha = _digest(receipt)

        con.execute(
            """INSERT INTO pythia_earn_funding
               (funding_id, funding_ref, pythia_addr, thr_amount, thc_minted,
                exchange_rate, pool_id, thr_tx_id, pool_event_id,
                treasury_entry_id, receipt_sha256, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (funding_id, ref, pythia_address, str(amount), str(thc_to_mint),
             str(rate), pool_id, thr_tx["tx_id"],
             pool_result["pool_event_id"], treasury_entry_id,
             receipt_sha, now),
        )

    return {
        "funding_id": funding_id,
        "funding_ref": ref,
        "thr_amount": str(amount),
        "thc_minted": str(thc_to_mint),
        "exchange_rate": str(rate),
        "pool_id": pool_id,
        "thr_tx_id": thr_tx["tx_id"],
        "pool_event_id": pool_result["pool_event_id"],
        "treasury_entry_id": treasury_entry_id,
        "receipt_sha256": receipt_sha,
        "idempotent": False,
    }


# ── THC Distribution ────────────────────────────────────────────────────

def distribute_thc(
    store,  # EarnAccountStore
    earn_user_id: str,
    thc_amount: str | Decimal,
    reason: str,
    *,
    dist_ref: str | None = None,
    source_funding_id: str | None = None,
) -> dict[str, Any]:
    """Distribute THC from earn_ad_treasury to a user's balance.

    Deducts from treasury, credits to user THC ledger as a confirmed entry.
    Idempotent on dist_ref.  Respects dormancy and account eligibility.
    """
    amount = _validate_thc_amount(thc_amount)
    ref = dist_ref or f"pyd_{int(time.time())}_{secrets.token_hex(6)}"
    dist_id = "pyd_" + secrets.token_hex(10)
    now = int(time.time())

    ensure_schema(store.db_path)
    with store._tx() as con:
        # Idempotency
        existing = con.execute(
            "SELECT * FROM pythia_earn_distributions WHERE dist_ref = ?",
            (ref,),
        ).fetchone()
        if existing:
            return {
                "dist_id": existing["dist_id"],
                "dist_ref": ref,
                "idempotent": True,
                "thc_amount": existing["thc_amount"],
            }

        # Verify user exists and is not dormant
        user = con.execute(
            "SELECT earn_user_id, email_verified FROM earn_accounts WHERE earn_user_id = ?",
            (earn_user_id,),
        ).fetchone()
        if not user:
            raise FundingError("unknown_earn_user")
        if not user["email_verified"]:
            raise FundingError("user_not_verified")

        dormant = con.execute(
            "SELECT is_dormant FROM earn_dormancy_status WHERE earn_user_id = ?",
            (earn_user_id,),
        ).fetchone()
        if dormant and dormant["is_dormant"]:
            raise FundingError("user_dormant")

        # Check treasury balance (inline, avoid nested _tx)
        treas_rows = con.execute(
            "SELECT amount FROM earn_ad_treasury",
        ).fetchall()
        treasury_bal = sum(
            (Decimal(r["amount"]) for r in treas_rows), Decimal("0"),
        )
        if treasury_bal < amount:
            raise FundingError("insufficient_treasury_balance")

        # Debit treasury
        treasury_debit_id = store._treasury_credit_in_tx(
            con, -amount,
            source_type="pythia_distribution",
            source_ref=dist_id,
            note=f"distribute {amount} THC to {earn_user_id}: {reason}",
        )

        # Credit user THC balance as confirmed entry
        entry_id = "thc_" + secrets.token_hex(8)
        con.execute(
            """INSERT INTO thc_ledger
               (entry_id, earn_user_id, source, source_ref,
                amount, state, note, created_at, updated_at)
               VALUES (?,?,?,?,?,'confirmed',?,?,?)""",
            (entry_id, earn_user_id, "pythia_distribution", dist_id,
             str(amount), reason, now, now),
        )

        # Store receipt
        receipt = {
            "dist_id": dist_id,
            "dist_ref": ref,
            "earn_user_id": earn_user_id,
            "thc_amount": str(amount),
            "reason": reason,
            "source_funding_id": source_funding_id,
            "entry_id": entry_id,
            "created_at": now,
        }
        receipt_sha = _digest(receipt)

        con.execute(
            """INSERT INTO pythia_earn_distributions
               (dist_id, dist_ref, earn_user_id, thc_amount, reason,
                source_funding_id, treasury_debit_id, receipt_sha256, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (dist_id, ref, earn_user_id, str(amount), reason,
             source_funding_id, treasury_debit_id, receipt_sha, now),
        )

    return {
        "dist_id": dist_id,
        "dist_ref": ref,
        "earn_user_id": earn_user_id,
        "thc_amount": str(amount),
        "reason": reason,
        "entry_id": entry_id,
        "receipt_sha256": receipt_sha,
        "idempotent": False,
    }


def batch_distribute(
    store,
    distributions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Distribute THC to multiple users in sequence.

    Each item: {earn_user_id, thc_amount, reason, dist_ref?}
    Returns summary with per-user results.
    """
    if len(distributions) > 100:
        raise FundingError("batch_too_large")

    results = []
    succeeded = 0
    failed = 0
    total_thc = Decimal("0")

    for item in distributions:
        try:
            result = distribute_thc(
                store,
                earn_user_id=item["earn_user_id"],
                thc_amount=item["thc_amount"],
                reason=item.get("reason", "pythia_batch_distribution"),
                dist_ref=item.get("dist_ref"),
                source_funding_id=item.get("source_funding_id"),
            )
            results.append({"ok": True, **result})
            succeeded += 1
            total_thc += Decimal(result["thc_amount"])
        except (FundingError, ValueError) as exc:
            results.append({
                "ok": False,
                "earn_user_id": item.get("earn_user_id"),
                "error": str(exc),
            })
            failed += 1

    return {
        "total_distributed": str(total_thc.quantize(_THC_SCALE)),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


# ── BTC Inflow Logging ──────────────────────────────────────────────────

def record_btc_inflow(
    store,
    block_height: int | None,
    tip_hash: str | None,
    source: str,
    raw_data: dict[str, Any],
) -> dict[str, Any]:
    """Record a BTC inflow observation from the offline node adapter."""
    log_id = "btcin_" + secrets.token_hex(8)
    now = int(time.time())

    ensure_schema(store.db_path)
    with store._tx() as con:
        con.execute(
            """INSERT INTO pythia_btc_inflow_log
               (log_id, block_height, tip_hash, source, raw_json, recorded_at)
               VALUES (?,?,?,?,?,?)""",
            (log_id, block_height, tip_hash, source,
             json.dumps(raw_data, default=str), now),
        )

    return {"log_id": log_id, "recorded_at": now}


def btc_inflow_summary(store, limit: int = 50) -> dict[str, Any]:
    """Return recent BTC inflow observations."""
    ensure_schema(store.db_path)
    with store._tx() as con:
        rows = con.execute(
            """SELECT * FROM pythia_btc_inflow_log
               ORDER BY recorded_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        total = con.execute(
            "SELECT COUNT(*) AS cnt FROM pythia_btc_inflow_log",
        ).fetchone()["cnt"]

    return {
        "total_observations": total,
        "recent": [dict(r) for r in rows],
    }


# ── Funding Status ──────────────────────────────────────────────────────

def funding_status(store) -> dict[str, Any]:
    """Return aggregate funding and distribution stats."""
    ensure_schema(store.db_path)
    with store._tx() as con:
        # Funding totals
        fund_rows = con.execute(
            "SELECT thr_amount, thc_minted, exchange_rate FROM pythia_earn_funding",
        ).fetchall()
        total_thr_locked = sum(
            (Decimal(r["thr_amount"]) for r in fund_rows), Decimal("0"),
        )
        total_thc_minted = sum(
            (Decimal(r["thc_minted"]) for r in fund_rows), Decimal("0"),
        )
        funding_count = len(fund_rows)

        # Distribution totals
        dist_rows = con.execute(
            "SELECT thc_amount FROM pythia_earn_distributions",
        ).fetchall()
        total_thc_distributed = sum(
            (Decimal(r["thc_amount"]) for r in dist_rows), Decimal("0"),
        )
        distribution_count = len(dist_rows)

        # Treasury balance (inline to avoid nested _tx)
        treas_rows = con.execute(
            "SELECT source_type, amount FROM earn_ad_treasury",
        ).fetchall()
        treas_total = Decimal("0")
        treas_by_source: dict[str, Decimal] = {}
        for r in treas_rows:
            amt = Decimal(r["amount"])
            treas_total += amt
            st = r["source_type"]
            treas_by_source[st] = treas_by_source.get(st, Decimal("0")) + amt

        # BTC observations
        btc_count = con.execute(
            "SELECT COUNT(*) AS cnt FROM pythia_btc_inflow_log",
        ).fetchone()["cnt"]
        latest_btc = con.execute(
            "SELECT block_height, tip_hash, recorded_at FROM pythia_btc_inflow_log ORDER BY recorded_at DESC LIMIT 1",
        ).fetchone()

    return {
        "exchange_rate": str(_rate()),
        "total_thr_locked": str(total_thr_locked),
        "total_thc_minted": str(total_thc_minted),
        "total_thc_distributed": str(total_thc_distributed),
        "thc_available_in_treasury": str(treas_total.quantize(_THC_SCALE)),
        "treasury_by_source": {
            k: str(v.quantize(_THC_SCALE)) for k, v in treas_by_source.items()
        },
        "funding_operations": funding_count,
        "distribution_operations": distribution_count,
        "btc_observations": btc_count,
        "latest_btc": dict(latest_btc) if latest_btc else None,
    }


# ── Validators ──────────────────────────────────────────────────────────

def _validate_amount(value: str | Decimal) -> Decimal:
    try:
        amt = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise FundingError("invalid_amount") from None
    if not amt.is_finite() or amt < _MIN_FUNDING or amt > _MAX_SINGLE_FUNDING:
        raise FundingError(
            f"amount_out_of_range: min={_MIN_FUNDING}, max={_MAX_SINGLE_FUNDING}"
        )
    return amt


def _validate_thc_amount(value: str | Decimal) -> Decimal:
    try:
        amt = Decimal(str(value)).quantize(_THC_SCALE)
    except (InvalidOperation, ValueError, TypeError):
        raise FundingError("invalid_thc_amount") from None
    if not amt.is_finite() or amt <= 0:
        raise FundingError("thc_amount_must_be_positive")
    return amt
