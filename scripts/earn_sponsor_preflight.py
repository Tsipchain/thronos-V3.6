"""Read-only preflight before requesting an offline Earn allocation. Never signs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import earn_funded_awards as awards


def check(con, now):
    if awards.sponsored_unlock_status(con)["reserved"]:
        raise ValueError("already_reserved")
    approval, plan = awards._approved(con)
    awards._check_evidence(con, plan, now)
    winners = plan["winners"]
    if ([w["rank"] for w in winners] != [1, 2, 3] or
            len({w["earn_user_id"] for w in winners}) != 3 or
            not winners[0]["sponsored_unlock"]):
        raise ValueError("unexpected_winners")
    uid = winners[0]["earn_user_id"]
    if awards._link(con, uid) or not awards._active_account(
            con, uid, allow_provider_participation=True):
        raise ValueError("check_beneficiary")
    treasury = plan["treasury_id"]
    key = bytes.fromhex(os.environ["EARN_TREASURY_ATTESTOR_ED25519_PUBKEY"])
    if len(key) != 32 or hashlib.sha256(key).hexdigest() != plan["attestor_key_sha256"]:
        raise ValueError("check_attestor")
    for w in winners[1:]:
        kind = f"rank{w['rank']}_thc"
        rows = con.execute("""
            SELECT r.*, c.settlement_ref, c.amount AS credit, d.amount AS debit
            FROM earn_funded_award_receipts r
            JOIN thc_ledger c ON c.entry_id=r.reference
            JOIN earn_thc_debits d ON d.source_ref=c.settlement_ref
            WHERE r.campaign_id=? AND r.kind=? AND c.earn_user_id=?
            AND c.source=? AND c.state IN ('paid','payable')
            AND d.source='funded_contest' AND d.earn_user_id=?
        """, (awards._LEADERBOARD_CAMPAIGN, kind, w["earn_user_id"],
              awards.SOURCE, treasury)).fetchall()
        if len(rows) != 1:
            raise ValueError("check_" + kind)
        row = rows[0]
        body = json.loads(row["receipt_json"])
        expected = dict(policy=awards.POLICY, campaign_id=awards._LEADERBOARD_CAMPAIGN,
                        kind=kind, reference=row["reference"], recipient=w["earn_user_id"],
                        plan_sha256=approval["plan_sha256"], treasury=treasury,
                        amount="5000.000000", debit_ref=row["settlement_ref"])
        if (body != expected or awards.digest(body) != row["sha256"] or
                any(awards._amount(row[k]) != 5000 for k in ("credit", "debit"))):
            raise ValueError("invalid_" + kind)
    free = awards._funding(con, treasury, plan["treasury_wallet"], now)
    if free < awards.SPONSORED_UNLOCK_TOTAL:
        raise ValueError("insufficient_verified_thc")
    return dict(reserved=False, rank2_and_3_ledger_verified=True,
                ledger_available_thc=str(free), pledge_thc=str(awards.SPONSORED_UNLOCK_TOTAL),
                next_step="independent_reconciliation_required", signed_minimum_thc="20025.000000")


def review(con, now, funding=None):
    result = check(con, now)
    if funding is not None:
        preview = awards.sponsored_unlock_preview(con, now, funding)
        if preview["blockers"] or preview["status"] != "ready_to_reserve_thc":
            raise ValueError("review_blocked:" + ",".join(preview["blockers"]))
        _, plan = awards._approved(con)
        if preview["plan"]["allocation_id"] == plan.get("allocation_id"):
            raise ValueError("fresh_allocation_required")
        result.update(next_step="interactive_confirmation_required",
                      plan_sha256=preview["sha256"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signed", action="store_true", help="also verify the current allocation")
    args = parser.parse_args()
    funding = None
    if args.signed:
        funding = json.loads(Path("/app/data/earn-awards-allocation.json").read_text())
        if not isinstance(funding, dict):
            raise ValueError("invalid_allocation")
    db = Path("/app/data/earn_accounts.db").resolve(strict=True)
    con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        print(json.dumps(review(con, int(time.time()), funding), indent=2))
    finally:
        con.close()


if __name__ == "__main__":
    main()
