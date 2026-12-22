"""Train2Earn → Earn THC reward settlement connector.

Fetches gym-verified eligibility receipts from the T2E service, verifies
HMAC signatures, and settles eligible events into real THC via the Pythia
distribution pipeline.  Every settlement is idempotent — keyed on the
stable T2E event_id — so replaying never double-pays.

Flow:
  1. Call T2E eligibility export (HMAC-authenticated)
  2. Verify each receipt signature
  3. Skip already-settled events
  4. Convert T2E reward to THC at configurable rate
  5. Distribute THC via pythia_earn_funding.distribute_thc()
  6. Record settlement with provenance

Environment:
  T2E_EARN_EXPORT_URL    — base URL of the T2E service
  T2E_EARN_EXPORT_SECRET — HMAC shared secret for eligibility export
  T2E_TO_THC_RATE        — conversion rate, default 1 T2E = 1 THC
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any

from services.pythia_earn_funding import (
    distribute_thc,
    ensure_schema as ensure_funding_schema,
    FundingError,
    _THC_SCALE,
)


class ConnectorError(Exception):
    pass


_DEFAULT_T2E_TO_THC = Decimal("1")  # 1 T2E point = 1 THC default

_schema_initialized: set[str] = set()


def _t2e_to_thc_rate() -> Decimal:
    raw = os.getenv("T2E_TO_THC_RATE", "")
    if raw:
        try:
            rate = Decimal(raw)
            if rate > 0:
                return rate
        except InvalidOperation:
            pass
    return _DEFAULT_T2E_TO_THC


def ensure_connector_schema(db_path: str) -> None:
    key = str(db_path)
    if key in _schema_initialized:
        return
    con = sqlite3.connect(db_path, timeout=15)
    try:
        con.execute(
            """CREATE TABLE IF NOT EXISTS t2e_earn_settlements (
                settlement_id TEXT PRIMARY KEY,
                t2e_event_id  TEXT NOT NULL UNIQUE,
                earn_user_id  TEXT NOT NULL,
                earn_user_ref TEXT NOT NULL,
                t2e_reward    TEXT NOT NULL,
                thc_amount    TEXT NOT NULL,
                conversion_rate TEXT NOT NULL,
                dist_ref      TEXT,
                tenant_id     TEXT,
                challenge_id  TEXT,
                receipt_signature TEXT,
                settled_at    INTEGER NOT NULL,
                status        TEXT NOT NULL DEFAULT 'settled'
            )"""
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_t2e_settle_user "
            "ON t2e_earn_settlements(earn_user_id)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_t2e_settle_event "
            "ON t2e_earn_settlements(t2e_event_id)"
        )
        con.commit()
    finally:
        con.close()
    _schema_initialized.add(key)


def _verify_receipt_signature(receipt: dict, secret: str) -> bool:
    sig = receipt.get("signature", "")
    if not sig:
        return False
    payload = {k: v for k, v in receipt.items() if k != "signature"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    expected = hmac.new(
        secret.encode(), canonical.encode(), hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def _is_already_settled(con: sqlite3.Connection, event_id: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM t2e_earn_settlements WHERE t2e_event_id = ?",
        (event_id,),
    ).fetchone()
    return row is not None


def settle_eligibility(
    store: Any,
    earn_user_id: str,
    earn_user_ref: str,
    receipts: list[dict],
    export_secret: str,
    *,
    dry_run: bool = False,
) -> dict:
    """Settle T2E eligibility receipts into THC rewards.

    Args:
        store: EarnAccountStore instance
        earn_user_id: Earn platform user ID to credit
        earn_user_ref: The earn_user_ref used in T2E linking
        receipts: List of receipt dicts from T2E eligibility export
        export_secret: HMAC secret for signature verification
        dry_run: If True, validate but don't distribute
    """
    if not earn_user_id or not earn_user_ref:
        raise ConnectorError("missing_user_identity")
    if not receipts:
        return {"settled": 0, "skipped": 0, "results": []}

    ensure_funding_schema(store.db_path)
    ensure_connector_schema(store.db_path)
    rate = _t2e_to_thc_rate()
    now = int(time.time())
    results = []
    settled = 0
    skipped = 0

    con = sqlite3.connect(store.db_path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        for receipt in receipts:
            event_id = receipt.get("event_id", "")
            if not event_id:
                results.append({"event_id": "", "status": "invalid_no_event_id"})
                skipped += 1
                continue

            if not _verify_receipt_signature(receipt, export_secret):
                results.append({"event_id": event_id, "status": "invalid_signature"})
                skipped += 1
                continue

            if receipt.get("status") != "eligible":
                results.append({"event_id": event_id, "status": "not_eligible"})
                skipped += 1
                continue

            if _is_already_settled(con, event_id):
                results.append({"event_id": event_id, "status": "already_settled"})
                skipped += 1
                continue

            t2e_reward = receipt.get("reward_t2e", "0")
            try:
                t2e_amount = Decimal(str(t2e_reward))
            except (InvalidOperation, TypeError):
                results.append({"event_id": event_id, "status": "invalid_reward"})
                skipped += 1
                continue

            if t2e_amount <= 0:
                results.append({"event_id": event_id, "status": "zero_reward"})
                skipped += 1
                continue

            thc_amount = (t2e_amount * rate).quantize(_THC_SCALE, ROUND_DOWN)
            if thc_amount <= 0:
                results.append({"event_id": event_id, "status": "below_minimum"})
                skipped += 1
                continue

            settlement_id = "t2es_" + secrets.token_hex(8)
            dist_ref = f"t2e_settle_{event_id}"

            if dry_run:
                results.append({
                    "event_id": event_id,
                    "status": "would_settle",
                    "thc_amount": str(thc_amount),
                })
                settled += 1
                continue

            try:
                dist_result = distribute_thc(
                    store,
                    earn_user_id,
                    str(thc_amount),
                    f"T2E gym reward: {receipt.get('source', 'gym')}",
                    dist_ref=dist_ref,
                )
            except FundingError as exc:
                results.append({
                    "event_id": event_id,
                    "status": "distribution_failed",
                    "error": str(exc),
                })
                skipped += 1
                continue

            con.execute(
                """INSERT INTO t2e_earn_settlements
                   (settlement_id, t2e_event_id, earn_user_id, earn_user_ref,
                    t2e_reward, thc_amount, conversion_rate, dist_ref,
                    tenant_id, challenge_id, receipt_signature, settled_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    settlement_id, event_id, earn_user_id, earn_user_ref,
                    str(t2e_amount), str(thc_amount), str(rate), dist_ref,
                    receipt.get("tenant_id", ""), receipt.get("challenge_id", ""),
                    receipt.get("signature", ""), now,
                ),
            )
            con.commit()

            results.append({
                "event_id": event_id,
                "status": "settled",
                "settlement_id": settlement_id,
                "thc_amount": str(thc_amount),
                "distribution_id": dist_result.get("distribution_id", ""),
            })
            settled += 1
    finally:
        con.close()

    return {
        "settled": settled,
        "skipped": skipped,
        "conversion_rate": str(rate),
        "results": results,
    }


def fetch_and_settle(
    store: Any,
    earn_user_id: str,
    earn_user_ref: str,
    *,
    t2e_base_url: str | None = None,
    export_secret: str | None = None,
    dry_run: bool = False,
) -> dict:
    """Fetch eligibility from T2E service and settle into THC.

    Uses httpx/urllib to call the T2E eligibility endpoint. Falls back
    to environment variables for URL and secret.
    """
    base = t2e_base_url or os.getenv("T2E_EARN_EXPORT_URL", "").rstrip("/")
    secret = export_secret or os.getenv("T2E_EARN_EXPORT_SECRET", "")
    if not base:
        raise ConnectorError("t2e_export_url_not_configured")
    if not secret:
        raise ConnectorError("t2e_export_secret_not_configured")

    import urllib.request
    import urllib.error

    url = f"{base}/api/internal/earn/eligibility/{earn_user_ref}"
    req = urllib.request.Request(url, headers={
        "X-T2E-Earn-Export-Key": secret,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise ConnectorError(f"t2e_api_error:{exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ConnectorError(f"t2e_connection_error:{exc.reason}") from exc

    if not data.get("ok"):
        raise ConnectorError(f"t2e_api_rejected:{data.get('error', 'unknown')}")

    receipts = data.get("receipts", [])
    return settle_eligibility(
        store, earn_user_id, earn_user_ref, receipts, secret,
        dry_run=dry_run,
    )


def settlement_history(store: Any, earn_user_id: str | None = None, limit: int = 50) -> list[dict]:
    """Return recent T2E settlements, optionally filtered by user."""
    ensure_connector_schema(store.db_path)
    con = sqlite3.connect(store.db_path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        if earn_user_id:
            rows = con.execute(
                """SELECT * FROM t2e_earn_settlements
                   WHERE earn_user_id = ?
                   ORDER BY settled_at DESC LIMIT ?""",
                (earn_user_id, min(limit, 500)),
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT * FROM t2e_earn_settlements
                   ORDER BY settled_at DESC LIMIT ?""",
                (min(limit, 500),),
            ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def settlement_summary(store: Any) -> dict:
    """Aggregate T2E settlement statistics."""
    ensure_connector_schema(store.db_path)
    con = sqlite3.connect(store.db_path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            """SELECT COUNT(*) AS total_settlements,
                      COALESCE(SUM(CAST(thc_amount AS REAL)), 0) AS total_thc_settled,
                      COALESCE(SUM(CAST(t2e_reward AS REAL)), 0) AS total_t2e_rewarded,
                      COUNT(DISTINCT earn_user_id) AS unique_users
               FROM t2e_earn_settlements WHERE status = 'settled'"""
        ).fetchone()
    finally:
        con.close()
    return {
        "total_settlements": row["total_settlements"],
        "total_thc_settled": str(Decimal(str(row["total_thc_settled"])).quantize(_THC_SCALE)),
        "total_t2e_rewarded": str(Decimal(str(row["total_t2e_rewarded"])).quantize(_THC_SCALE)),
        "unique_users": row["unique_users"],
        "conversion_rate": str(_t2e_to_thc_rate()),
    }
