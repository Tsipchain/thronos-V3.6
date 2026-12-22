"""Record provisional contest commitments without creating spendable funds.

Only a local operator may invoke this through the explicit approval tool.
No provider clearance, treasury debit, THR transfer or wallet unlock is inferred.
"""
import hmac
import json
import secrets

from services.earn_award_review import review
from services.earn_account import _LEADERBOARD_CAMPAIGN

SOURCE = "pythia_contest_advance"


def advance(con, now, expected_sha256, operator, *, approve_provisional=False):
    """Requires an immediate transaction; credits remain pending and unspendable."""
    if not con.in_transaction:
        raise ValueError("transaction_required")
    if (not operator or len(operator) > 80 or
            not all(c.isascii() and (c.isalnum() or c in "-_.") for c in operator)):
        raise ValueError("operator_label_required")
    result = review(con, now)
    if not expected_sha256 or not hmac.compare_digest(result["sha256"], expected_sha256):
        raise ValueError("review_changed")
    plan = result["plan"]
    blockers = set(plan["blockers"])
    if "pending_receipts" in blockers and approve_provisional:
        blockers.remove("pending_receipts")
    if blockers:
        raise ValueError("review_blocked")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_contest_advances (
        campaign_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, plan_json TEXT NOT NULL,
        operator_label TEXT NOT NULL, created_at INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status='pending_funding')
    )""")
    for action in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS earn_advances_no_{action.lower()}
            BEFORE {action} ON earn_contest_advances
            BEGIN SELECT RAISE(ABORT,'immutable_contest_advance'); END""")
    prior = con.execute("SELECT sha256 FROM earn_contest_advances WHERE campaign_id=?",
                        (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if prior:
        if prior["sha256"] != result["sha256"]:
            raise ValueError("advance_conflict")
        return {"status": "pending_funding", "existing": True, "sha256": result["sha256"]}
    has_review = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='earn_award_reviews'"
    ).fetchone()
    if has_review:
        recorded = con.execute("SELECT sha256 FROM earn_award_reviews WHERE campaign_id=?",
                               (_LEADERBOARD_CAMPAIGN,)).fetchone()
        if recorded and recorded["sha256"] != result["sha256"]:
            raise ValueError("review_record_conflict")
    for winner in plan["winners"]:
        if winner["prize_token"] != "THC":
            continue  # THR requires its own verified chain settlement.
        ref = f"{_LEADERBOARD_CAMPAIGN}:rank:{winner['rank']}"
        if con.execute("SELECT 1 FROM thc_ledger WHERE source=? AND source_ref=?",
                       (SOURCE, ref)).fetchone():
            raise ValueError("advance_entry_conflict")
        entry = "thc_" + secrets.token_urlsafe(18)
        amount = "5000.000000"
        con.execute("""INSERT INTO thc_ledger
            (entry_id,earn_user_id,source,source_ref,amount,state,note,created_at,updated_at)
            VALUES (?,?,?,?,?,'pending',?,?,?)""",
            (entry, winner["earn_user_id"], SOURCE, ref, amount,
             "Provisional contest award; funding required", now, now))
        con.execute("""INSERT INTO thc_ledger_audit
            (audit_id,entry_id,event_ref,event_type,state,provider_status,occurred_at,details)
            VALUES (?,?,?,'contest_advance_pending','pending',NULL,?,?)""",
            ("audit_" + secrets.token_urlsafe(18), entry, "advance:" + ref, now,
             json.dumps({"review_sha256": result["sha256"], "operator": operator},
                        sort_keys=True)))
    con.execute("""INSERT INTO earn_contest_advances
        (campaign_id,sha256,plan_json,operator_label,created_at,status)
        VALUES (?,?,?,?,?,'pending_funding')""",
        (_LEADERBOARD_CAMPAIGN, result["sha256"], json.dumps(plan, sort_keys=True),
         operator, now))
    return {"status": "pending_funding", "existing": False, "sha256": result["sha256"]}
