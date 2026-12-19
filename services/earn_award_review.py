"""Operator-only review of the first Earn cycle. Never transfers assets.

Uses the same receipt predicate and cycle boundaries as the public leaderboard.
The local operator must review funding and subsequent reversals separately.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import sqlite3

from services.earn_account import (
    _LEADERBOARD_START, _LEADERBOARD_END, _LEADERBOARD_CAMPAIGN,
    _VERIFIED_PROVIDER_RECEIPT_SQL,
)

POLICY = "earn-beta-awards-review-v1"
PRIZES = {1: ("THR", "1"), 2: ("THC", "5000"), 3: ("THC", "5000")}


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def review(con: sqlite3.Connection, now: int) -> dict:
    """Read a consistent snapshot; caller owns the transaction."""
    blockers = []
    if now < _LEADERBOARD_END:
        blockers.append("cycle_not_ended")
    rows = con.execute(
        f"""SELECT l.entry_id, l.earn_user_id, l.amount, l.state,
                   COALESCE(l.received_at, l.created_at) AS received
            FROM thc_ledger l
            WHERE l.state IN ('pending','confirmed','payable','paid')
              AND COALESCE(l.received_at, l.created_at) >= ?
              AND COALESCE(l.received_at, l.created_at) < ?
              AND COALESCE(l.received_at, l.created_at) <= ?
              AND {_VERIFIED_PROVIDER_RECEIPT_SQL}
            ORDER BY l.entry_id""",
        (_LEADERBOARD_START, _LEADERBOARD_END, now),
    ).fetchall()
    scores = defaultdict(Decimal)
    evidence = []
    for row in rows:
        try:
            amount = Decimal(row["amount"])
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("invalid_ledger_amount") from None
        if not amount.is_finite() or amount <= 0:
            raise ValueError("invalid_ledger_amount")
        scores[row["earn_user_id"]] += amount
        evidence.append([row["entry_id"], row["earn_user_id"], str(amount),
                         row["state"], row["received"]])
        if row["state"] == "pending" and "pending_receipts" not in blockers:
            blockers.append("pending_receipts")
    ranked = sorted(scores, key=lambda uid: (-scores[uid], uid))
    if not ranked:
        blockers.append("no_eligible_receipts")
    # The published ranking shares ranks on ties. Do not assign different
    # prizes using an arbitrary identity ordering.
    for index, uid in enumerate(ranked):
        if index >= 3:
            break
        if ((index and scores[ranked[index - 1]] == scores[uid]) or
                (index + 1 < len(ranked) and scores[ranked[index + 1]] == scores[uid])):
            if "prize_rank_tie" not in blockers:
                blockers.append("prize_rank_tie")
    winners = []
    for rank, uid in enumerate(ranked[:3], 1):
        linked = con.execute(
            "SELECT 1 FROM earn_wallet_links WHERE earn_user_id=?", (uid,)
        ).fetchone() is not None
        status = con.execute(
            "SELECT is_dormant FROM earn_dormancy_status WHERE earn_user_id=?", (uid,)
        ).fetchone()
        if status and status["is_dormant"] and "winner_dormancy_review" not in blockers:
            blockers.append("winner_dormancy_review")
        token, amount = PRIZES[rank]
        winners.append({"rank": rank, "earn_user_id": uid, "score": str(scores[uid]),
                        "prize_token": token, "prize_amount": amount,
                        "wallet_linked": linked, "sponsored_unlock": rank == 1 and not linked})
    plan = {"policy": POLICY, "campaign_id": _LEADERBOARD_CAMPAIGN,
            "starts_at": _LEADERBOARD_START, "ends_at": _LEADERBOARD_END,
            "evidence_sha256": _digest(evidence), "winners": winners,
            "blockers": blockers}
    return {"plan": plan, "sha256": _digest(plan)}


def record(con: sqlite3.Connection, now: int, expected_sha256: str, operator: str) -> dict:
    """Record an immutable review, not a payment. Requires BEGIN IMMEDIATE."""
    if not con.in_transaction:
        raise ValueError("transaction_required")
    if not operator or len(operator) > 80 or not all(c.isalnum() or c in "-_." for c in operator):
        raise ValueError("operator_label_required")
    result = review(con, now)
    if not expected_sha256 or not hmac.compare_digest(result["sha256"], expected_sha256):
        raise ValueError("review_changed")
    if result["plan"]["blockers"]:
        raise ValueError("review_blocked")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_award_reviews (
        campaign_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, plan_json TEXT NOT NULL,
        operator_label TEXT NOT NULL, recorded_at INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status = 'awaiting_funding')
    )""")
    for action in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS earn_award_reviews_no_{action.lower()}
            BEFORE {action} ON earn_award_reviews
            BEGIN SELECT RAISE(ABORT,'immutable_award_review'); END""")
    prior = con.execute("SELECT sha256 FROM earn_award_reviews WHERE campaign_id=?",
                        (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if prior:
        if prior["sha256"] != result["sha256"]:
            raise ValueError("recorded_review_conflict")
        return {"sha256": result["sha256"], "status": "awaiting_funding", "existing": True}
    con.execute("""INSERT INTO earn_award_reviews
        (campaign_id,sha256,plan_json,operator_label,recorded_at,status)
        VALUES (?,?,?,?,?,'awaiting_funding')""",
        (_LEADERBOARD_CAMPAIGN, result["sha256"], json.dumps(result["plan"], sort_keys=True),
         operator, now))
    return {"sha256": result["sha256"], "status": "awaiting_funding", "existing": False}
