"""Local operator settlement for the original Earn contest.

THC transfers and sponsorship reservations share the Earn SQLite transaction.
THR is a separate chain: only an already confirmed, independently read chain
transfer can complete that leg. This module never signs or sends transactions.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
import re
import sqlite3
import secrets
from datetime import datetime, timezone

from services.earn_account import (
    EarnAccountStore, EarnError, _LEADERBOARD_CAMPAIGN, _VERIFIED_PROVIDER_RECEIPT_SQL,
)
from services.earn_award_review import review

SOURCE = "pythia_contest_advance"
POLICY = "earn-funded-awards-v1"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("ascii")).hexdigest()


def _amount(value):
    try:
        n = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("invalid_amount") from None
    if not n.is_finite() or n < 0:
        raise ValueError("invalid_amount")
    return n


def _transaction(con):
    if not con.in_transaction:
        raise ValueError("transaction_required")


def _operator(value):
    if not value or len(value) > 80 or not all(
        c.isascii() and (c.isalnum() or c in "-_.") for c in value
    ):
        raise ValueError("invalid_operator")


def verify_funding(envelope, now, treasury_id, treasury_wallet):
    """Verify an independent treasury custodian's allocation, never Pythia's claim.

    The pinned public key is provisioned in protected operator configuration.
    No signing key or signing operation is used by this package.
    """
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
    except ImportError:
        raise ValueError("treasury_attestation_invalid") from None
    try:
        key = bytes.fromhex(os.environ["EARN_TREASURY_ATTESTOR_ED25519_PUBKEY"])
        payload = envelope["payload"]
        signature = bytes.fromhex(envelope["signature"])
        Ed25519PublicKey.from_public_bytes(key).verify(
            signature, json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                  ensure_ascii=True).encode("ascii"))
        if (set(payload) != {"domain", "campaign_id", "allocation_id", "treasury_id",
                             "treasury_wallet", "thc_available", "thr_available",
                             "evidence_sha256", "issued_at", "expires_at"} or
            payload["domain"] != "thronos/earn/treasury-allocation/v1" or
            payload["campaign_id"] != _LEADERBOARD_CAMPAIGN or
            payload["treasury_id"] != treasury_id or payload["treasury_wallet"] != treasury_wallet or
            not isinstance(payload["allocation_id"], str) or
            not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", payload["allocation_id"]) or
            not re.fullmatch(r"[0-9a-f]{64}", payload["evidence_sha256"]) or
            not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,6})?", payload["thc_available"]) or
            not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,6})?", payload["thr_available"]) or
            type(payload["issued_at"]) is not int or type(payload["expires_at"]) is not int or
            not payload["issued_at"] <= now < payload["expires_at"] or
            payload["expires_at"] - payload["issued_at"] > 900):
            raise ValueError
        _amount(payload["thc_available"])
        _amount(payload["thr_available"])
        return {**payload, "attestor_key_sha256": hashlib.sha256(key).hexdigest()}
    except (KeyError, TypeError, ValueError, InvalidSignature):
        raise ValueError("treasury_attestation_invalid") from None


def _schema(con):
    _transaction(con)
    con.execute("""CREATE TABLE IF NOT EXISTS earn_funded_awards (
        campaign_id TEXT PRIMARY KEY, plan_sha256 TEXT NOT NULL,
        plan_json TEXT NOT NULL, operator_label TEXT NOT NULL,
        approved_at INTEGER NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_funded_award_receipts (
        campaign_id TEXT NOT NULL, kind TEXT NOT NULL, reference TEXT NOT NULL,
        receipt_json TEXT NOT NULL, sha256 TEXT NOT NULL, created_at INTEGER NOT NULL,
        PRIMARY KEY(campaign_id,kind), UNIQUE(kind,reference))""")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_contest_sponsorships (
        pledge_id TEXT PRIMARY KEY REFERENCES earn_wallet_unlock_pledges(pledge_id),
        treasury_user_id TEXT NOT NULL REFERENCES earn_accounts(earn_user_id),
        beneficiary_id TEXT NOT NULL REFERENCES earn_accounts(earn_user_id),
        campaign_id TEXT NOT NULL UNIQUE)""")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_contest_thr_claims (
        campaign_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, claim_json TEXT NOT NULL,
        operator_label TEXT NOT NULL, claimed_at INTEGER NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_contest_funding_proofs (
        sha256 TEXT PRIMARY KEY, envelope_json TEXT NOT NULL, public_key_hex TEXT NOT NULL,
        recorded_at INTEGER NOT NULL)""")
    for table in ("earn_funded_awards", "earn_funded_award_receipts",
                  "earn_contest_sponsorships", "earn_contest_thr_claims", "earn_contest_funding_proofs"):
        for action in ("UPDATE", "DELETE"):
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()}
                BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT,'immutable_funded_award'); END""")


def _proof(con, funding, now):
    con.execute("INSERT OR IGNORE INTO earn_contest_funding_proofs VALUES (?,?,?,?)",
                (digest(funding), json.dumps(funding, sort_keys=True),
                 os.environ["EARN_TREASURY_ATTESTOR_ED25519_PUBKEY"], now))


def _receipt(con, kind, reference, body, now):
    payload = {"policy": POLICY, "campaign_id": _LEADERBOARD_CAMPAIGN,
               "kind": kind, "reference": reference, **body}
    sha = digest(payload)
    con.execute("""INSERT INTO earn_funded_award_receipts
        VALUES (?,?,?,?,?,?)""", (_LEADERBOARD_CAMPAIGN, kind, reference,
        json.dumps(payload, sort_keys=True), sha, now))
    return sha


def _table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (name,)).fetchone() is not None


def _link(con, uid):
    row = con.execute("SELECT wallet_address,public_key FROM earn_wallet_links "
                      "WHERE earn_user_id=?", (uid,)).fetchone()
    return dict(row) if row and row["wallet_address"] and row["public_key"] else None


def _active_account(con, uid, *, allow_service=False):
    row = con.execute(
        "SELECT email_verified, account_kind FROM earn_accounts WHERE earn_user_id=?",
        (uid,),
    ).fetchone()
    dormant = con.execute("SELECT is_dormant FROM earn_dormancy_status WHERE earn_user_id=?",
                          (uid,)).fetchone()
    verified = bool(row and row["email_verified"])
    service = bool(allow_service and row and row["account_kind"] == "service")
    return bool((verified or service) and not (dormant and dormant["is_dormant"]))


def _service_identity_wallet(treasury_wallet):
    """Wallet proving the Earn service identity; defaults to the treasury."""
    wallet = os.getenv("EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS", "").strip()
    if len(wallet) >= 2 and wallet[0] == wallet[-1] and wallet[0] in "\"'":
        wallet = wallet[1:-1]
    return wallet.upper() if wallet else treasury_wallet


def _funding(con, treasury_id, treasury_wallet):
    """Conservative spendable balance backed only by verified provider credits.

    The Earn identity may use a dedicated signer wallet. Funding remains
    bound to the configured treasury address, and unverified credits never
    count. Subtract all existing locks, fees and debits through the shared
    balance calculation, including settled wallet pledges.
    """
    link = _link(con, treasury_id)
    identity_wallet = _service_identity_wallet(treasury_wallet)
    if not treasury_id or not treasury_wallet or not link or link["wallet_address"] != identity_wallet:
        raise ValueError("treasury_identity_unverified")
    if not _active_account(con, treasury_id, allow_service=True):
        raise ValueError("treasury_account_ineligible")
    rows = con.execute(f"""SELECT l.amount FROM thc_ledger l
        WHERE l.earn_user_id=? AND l.state IN ('confirmed','payable')
        AND {_VERIFIED_PROVIDER_RECEIPT_SQL}""", (treasury_id,)).fetchall()
    verified = sum((_amount(r["amount"]) for r in rows), Decimal(0))
    all_rows = con.execute("""SELECT amount FROM thc_ledger WHERE earn_user_id=?
        AND state IN ('confirmed','payable')""", (treasury_id,)).fetchall()
    total = sum((_amount(r["amount"]) for r in all_rows), Decimal(0))
    # Use the same deductions as the Earn store, without flooring away debt.
    deductions = sum((_amount(r[0]) for r in con.execute(
        "SELECT amount FROM earn_thc_debits WHERE earn_user_id=?", (treasury_id,))), Decimal(0))
    deductions += sum((_amount(r[0]) for r in con.execute(
        """SELECT sp.amount FROM earn_staking_positions sp JOIN earn_staking_pools p
        ON p.pool_id=sp.pool_id WHERE sp.earn_user_id=? AND sp.status='active'
        AND p.token='THC'""", (treasury_id,))), Decimal(0))
    deductions += sum((_amount(r[0]) for r in con.execute(
        "SELECT amount FROM earn_staking_fees WHERE earn_user_id=? AND token='THC'",
        (treasury_id,))), Decimal(0))
    deductions += sum((_amount(r[0]) for r in con.execute(
        """SELECT amount FROM earn_thc_reservations WHERE earn_user_id=?
        AND state IN ('reserved','settling','settled')""", (treasury_id,))), Decimal(0))
    return min(total, verified) - deductions


def preview(con, now, treasury_id, treasury_wallet, thr_balance, funding):
    """Read-only plan; treasury identity must come from protected server config."""
    result = review(con, now)
    blockers = list(result["plan"]["blockers"])
    winners = result["plan"]["winners"]
    if len(winners) != 3:
        blockers.append("three_winners_required")
    if any(w["earn_user_id"] == treasury_id for w in winners):
        blockers.append("treasury_is_recipient")
    for w in winners:
        if not _active_account(con, w["earn_user_id"]):
            blockers.append("recipient_ineligible")
    sponsor = bool(winners and not _link(con, winners[0]["earn_user_id"]))
    required = Decimal(10000) + (EarnAccountStore._WALLET_UNLOCK_THC if sponsor else 0)
    try:
        available = _funding(con, treasury_id, treasury_wallet)
    except ValueError as exc:
        blockers.append(str(exc))
        available = Decimal(0)
    if available < required:
        blockers.append("insufficient_verified_thc")
    # Existing fast-transfer fee: max(1 * 0.005, 0.001).
    if _amount(thr_balance) < Decimal("1.005000"):
        blockers.append("insufficient_gross_thr")
    try:
        allocation = verify_funding(funding, now, treasury_id, treasury_wallet)
        if (_amount(allocation["thc_available"]) < required or
            _amount(allocation["thr_available"]) < Decimal("1.005000")):
            blockers.append("insufficient_attested_funding")
    except ValueError as exc:
        blockers.append(str(exc))
        allocation = {}
    plan = {"policy": POLICY, "campaign_id": _LEADERBOARD_CAMPAIGN,
            "review_sha256": result["sha256"],
            "evidence_sha256": result["plan"]["evidence_sha256"], "treasury_id": treasury_id,
            "treasury_wallet": treasury_wallet, "winners": winners,
            "rank1_wallet": _link(con, winners[0]["earn_user_id"]) if winners else None,
            "sponsor_unlock": sponsor, "required_thc": str(required),
            "thr_transfer_cost": "1.005000",
            "allocation_id": allocation.get("allocation_id"),
            "funding_evidence_sha256": allocation.get("evidence_sha256"),
            "attestor_key_sha256": allocation.get("attestor_key_sha256"),
            "funding_proof_sha256": digest(funding) if allocation else None}
    return {"plan": plan, "sha256": digest(plan), "available_thc": str(max(Decimal(0), available)),
            "gross_thr": str(_amount(thr_balance)),
            "blockers": sorted(set(blockers))}


def settle_thc(con, now, treasury_id, treasury_wallet, thr_balance, funding, expected_sha256, operator,
               *, confirm_unencumbered_thr=False):
    """Run only inside BEGIN IMMEDIATE; caller commits or rolls back on error."""
    _transaction(con)
    _operator(operator)
    if not confirm_unencumbered_thr:
        raise ValueError("unencumbered_thr_approval_required")
    _schema(con)
    prior = con.execute("SELECT plan_sha256 FROM earn_funded_awards WHERE campaign_id=?",
                        (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if prior:
        if not hmac.compare_digest(prior["plan_sha256"], expected_sha256):
            raise ValueError("settlement_conflict")
        return {"existing": True, "sha256": prior["plan_sha256"]}
    p = preview(con, now, treasury_id, treasury_wallet, thr_balance, funding)
    if not hmac.compare_digest(p["sha256"], expected_sha256):
        raise ValueError("approval_changed")
    if p["blockers"]:
        raise ValueError("settlement_blocked")
    plan = p["plan"]
    advance = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='earn_contest_advances'").fetchone()
    if advance:
        old = con.execute("SELECT sha256 FROM earn_contest_advances WHERE campaign_id=?",
                          (_LEADERBOARD_CAMPAIGN,)).fetchone()
        if old and old["sha256"] != plan["review_sha256"]:
            raise ValueError("advance_review_conflict")
    if _table(con, "earn_award_reviews"):
        old = con.execute("SELECT sha256 FROM earn_award_reviews WHERE campaign_id=?",
                          (_LEADERBOARD_CAMPAIGN,)).fetchone()
        if old and old["sha256"] != plan["review_sha256"]:
            raise ValueError("award_review_conflict")
    _proof(con, funding, now)
    con.execute("INSERT INTO earn_funded_awards VALUES (?,?,?,?,?)",
                (_LEADERBOARD_CAMPAIGN, p["sha256"], json.dumps(plan, sort_keys=True), operator, now))
    for w in plan["winners"][1:]:
        ref = f"{_LEADERBOARD_CAMPAIGN}:rank:{w['rank']}"
        debit_ref = "funded:" + ref
        entry = con.execute("SELECT * FROM thc_ledger WHERE source=? AND source_ref=?",
                            (SOURCE, ref)).fetchone()
        if entry:
            if (entry["earn_user_id"] != w["earn_user_id"] or
                _amount(entry["amount"]) != 5000 or entry["state"] != "pending"):
                raise ValueError("advance_entry_conflict")
            entry_id = entry["entry_id"]
        else:
            entry_id = "thc_" + secrets.token_urlsafe(18)
            con.execute("""INSERT INTO thc_ledger
                (entry_id,earn_user_id,source,source_ref,amount,state,note,created_at,updated_at)
                VALUES (?,?,?,?,?,'pending',?,?,?)""",
                (entry_id, w["earn_user_id"], SOURCE, ref, "5000.000000",
                 "Funded contest award", now, now))
        con.execute("INSERT INTO earn_thc_debits VALUES (?,?,?,?,?,?,?)",
                    ("thcd_" + secrets.token_urlsafe(18), treasury_id, "funded_contest",
                     debit_ref, _LEADERBOARD_CAMPAIGN, "5000.000000", now))
        con.execute("""UPDATE thc_ledger SET state='payable',settlement_ref=?,updated_at=?
            WHERE entry_id=? AND state='pending'""", (debit_ref, now, entry_id))
        con.execute("""INSERT INTO thc_ledger_audit
            (audit_id,entry_id,event_ref,event_type,state,provider_status,occurred_at,details)
            VALUES (?,?,?,'contest_funded','payable',NULL,?,?)""",
            ("audit_" + secrets.token_urlsafe(18), entry_id, debit_ref, now,
             json.dumps({"plan_sha256": p["sha256"], "operator": operator}, sort_keys=True)))
        _receipt(con, "rank" + str(w["rank"]) + "_thc", entry_id,
                 {"plan_sha256": p["sha256"], "recipient": w["earn_user_id"],
                  "treasury": treasury_id, "amount": "5000.000000",
                  "debit_ref": debit_ref}, now)
    if plan["sponsor_unlock"]:
        uid = plan["winners"][0]["earn_user_id"]
        total = EarnAccountStore._WALLET_UNLOCK_THC
        locked = (total * EarnAccountStore._WALLET_UNLOCK_LOCK_RATIO).quantize(Decimal("0.000001"))
        rid, pid = "thcr_" + secrets.token_urlsafe(18), "ewp_" + secrets.token_urlsafe(18)
        con.execute("""INSERT INTO earn_thc_reservations
            (reservation_id,earn_user_id,reservation_type,amount,state,source_ref,
             idempotency_key,created_at,updated_at)
            VALUES (?,?,'wallet_settlement',?,'reserved',?,?,?,?)""",
            (rid, treasury_id, str(total), pid, "contest:" + _LEADERBOARD_CAMPAIGN, now, now))
        con.execute("""INSERT INTO earn_wallet_unlock_pledges
            (pledge_id,earn_user_id,reservation_id,pledge_kind,total_thc,permanently_locked_thc,
             burn_eligible_thc,status,idempotency_key,created_at)
            VALUES (?,?,?,'sponsored',?,?,?,'reserved',?,?)""",
            (pid, uid, rid, str(total), str(locked), str(total - locked),
             "contest:" + _LEADERBOARD_CAMPAIGN, now))
        con.execute("INSERT INTO earn_contest_sponsorships VALUES (?,?,?,?)",
                    (pid, treasury_id, uid, _LEADERBOARD_CAMPAIGN))
        _receipt(con, "rank1_sponsorship", pid,
                 {"plan_sha256": p["sha256"], "recipient": uid, "treasury": treasury_id,
                  "amount": str(total), "reservation_id": rid}, now)
    return {"existing": False, "sha256": p["sha256"]}


def sponsored_reservation(con, pledge, beneficiary):
    """Only the verified wallet-link path may consume a funded sponsorship."""
    row = con.execute("""SELECT s.treasury_user_id, r.earn_user_id, r.amount, r.state,
        r.reservation_type, r.source_ref FROM earn_contest_sponsorships s
        JOIN earn_thc_reservations r ON r.reservation_id=?
        WHERE s.pledge_id=? AND s.beneficiary_id=? AND s.campaign_id=?""",
        (pledge["reservation_id"], pledge["pledge_id"], beneficiary,
         _LEADERBOARD_CAMPAIGN)).fetchone()
    if (not row or row["earn_user_id"] != row["treasury_user_id"] or
        row["state"] != "reserved" or row["reservation_type"] != "wallet_settlement" or
        row["source_ref"] != pledge["pledge_id"] or
        _amount(row["amount"]) != EarnAccountStore._WALLET_UNLOCK_THC or
        _amount(pledge["total_thc"]) != EarnAccountStore._WALLET_UNLOCK_THC):
        raise EarnError("invalid_sponsored_reservation")
    return row["treasury_user_id"]


def _approved(con):
    if not _table(con, "earn_funded_awards"):
        raise ValueError("settlement_not_approved")
    row = con.execute("SELECT * FROM earn_funded_awards WHERE campaign_id=?",
                      (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if not row:
        raise ValueError("settlement_not_approved")
    plan = json.loads(row["plan_json"])
    if digest(plan) != row["plan_sha256"]:
        raise ValueError("settlement_plan_corrupt")
    return row, plan


def _check_evidence(con, plan, now):
    current = review(con, now)["plan"]
    if (current["evidence_sha256"] != plan["evidence_sha256"] or current["blockers"] or
        [(w["rank"], w["earn_user_id"], w["score"]) for w in current["winners"]] !=
        [(w["rank"], w["earn_user_id"], w["score"]) for w in plan["winners"]]):
        raise ValueError("award_evidence_changed")


def _chain_time(value):
    try:
        return int(datetime.strptime(value, "%Y-%m-%d %H:%M:%S UTC")
                   .replace(tzinfo=timezone.utc).timestamp())
    except (ValueError, TypeError):
        raise ValueError("invalid_chain_timestamp") from None


def thr_claim_preview(con, now):
    """Bind the one external THR payment to the verified recipient."""
    approval, plan = _approved(con)
    _check_evidence(con, plan, now)
    uid = plan["winners"][0]["earn_user_id"]
    link = _link(con, uid)
    if not link or not _active_account(con, uid):
        raise ValueError("recipient_wallet_unverified")
    if plan["rank1_wallet"] and link != plan["rank1_wallet"]:
        raise ValueError("recipient_wallet_changed")
    if plan["sponsor_unlock"]:
        row = con.execute("""SELECT p.* FROM earn_wallet_unlock_pledges p
            JOIN earn_contest_sponsorships s ON s.pledge_id=p.pledge_id
            WHERE s.campaign_id=? AND s.beneficiary_id=?""",
            (_LEADERBOARD_CAMPAIGN, uid)).fetchone()
        if not row or row["status"] != "settled" or row["wallet_address"] != link["wallet_address"]:
            raise ValueError("sponsored_wallet_not_completed")
    body = {"policy": POLICY, "campaign_id": _LEADERBOARD_CAMPAIGN,
            "plan_sha256": approval["plan_sha256"], "recipient": uid,
            "wallet": link, "treasury": plan["treasury_wallet"], "amount": "1"}
    return {"body": body, "sha256": digest(body)}


def claim_thr(con, now, gross_thr, funding, expected_sha256, operator, *, confirm_unencumbered_thr=False):
    """One durable handoff. A repeated claim never authorizes another payment."""
    _transaction(con)
    _operator(operator)
    if not confirm_unencumbered_thr:
        raise ValueError("unencumbered_thr_approval_required")
    p = thr_claim_preview(con, now)
    _, plan = _approved(con)
    allocation = verify_funding(funding, now, plan["treasury_id"], plan["treasury_wallet"])
    if (allocation["allocation_id"] != plan["allocation_id"] or
        allocation["evidence_sha256"] != plan["funding_evidence_sha256"] or
        allocation["attestor_key_sha256"] != plan["attestor_key_sha256"] or
        _amount(allocation["thr_available"]) < Decimal("1.005000")):
        raise ValueError("treasury_allocation_changed")
    if not hmac.compare_digest(p["sha256"], expected_sha256):
        raise ValueError("approval_changed")
    if _amount(gross_thr) < Decimal("1.005000"):
        raise ValueError("insufficient_gross_thr")
    _schema(con)
    prior = con.execute("SELECT sha256 FROM earn_contest_thr_claims WHERE campaign_id=?",
                        (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if prior:
        if prior["sha256"] != p["sha256"]:
            raise ValueError("thr_claim_conflict")
        return {"new_claim": False, "status": "inspect_chain_do_not_resend"}
    _proof(con, funding, now)
    con.execute("INSERT INTO earn_contest_thr_claims VALUES (?,?,?,?,?)",
                (_LEADERBOARD_CAMPAIGN, p["sha256"], json.dumps(p["body"], sort_keys=True),
                 operator, now))
    return {"new_claim": True, "status": "manual_payment_required"}


def thr_receipt_preview(con, now, chain, tx_id):
    """Inspect an authoritative chain snapshot, never a user-supplied receipt."""
    approval, plan = _approved(con)
    p = thr_claim_preview(con, now)
    claim = con.execute("SELECT * FROM earn_contest_thr_claims WHERE campaign_id=?",
                        (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if not claim or claim["sha256"] != p["sha256"] or digest(json.loads(claim["claim_json"])) != p["sha256"]:
        raise ValueError("thr_claim_required")
    uid = p["body"]["recipient"]
    link = p["body"]["wallet"]
    matches = [t for t in chain if isinstance(t, dict) and t.get("tx_id") == tx_id]
    if not tx_id or len(matches) != 1:
        raise ValueError("chain_transaction_not_unique")
    tx = matches[0]
    if (tx.get("type") != "transfer" or tx.get("status") != "confirmed" or
        tx.get("from") != plan["treasury_wallet"] or tx.get("to") != link["wallet_address"] or
        tx.get("from") == tx.get("to") or _amount(tx.get("amount")) != 1 or
        _chain_time(tx.get("timestamp")) < claim["claimed_at"] or
        _chain_time(tx.get("timestamp")) > now):
        raise ValueError("chain_transaction_mismatch")
    body = {"plan_sha256": approval["plan_sha256"], "recipient": uid,
            "claim_sha256": p["sha256"],
            "wallet_address": link["wallet_address"], "treasury": plan["treasury_wallet"],
            "amount": "1", "chain_tx_sha256": digest(tx), "tx_id": tx_id}
    return {"body": body, "sha256": digest(body)}


def record_thr(con, now, chain, tx_id, expected_sha256, operator):
    _transaction(con)
    _operator(operator)
    p = thr_receipt_preview(con, now, chain, tx_id)
    if not hmac.compare_digest(p["sha256"], expected_sha256):
        raise ValueError("approval_changed")
    prior = con.execute("""SELECT sha256,receipt_json FROM earn_funded_award_receipts
        WHERE campaign_id=? AND kind='rank1_thr'""", (_LEADERBOARD_CAMPAIGN,)).fetchone()
    if prior:
        body = json.loads(prior["receipt_json"])
        if any(body.get(k) != v for k, v in p["body"].items()):
            raise ValueError("thr_receipt_conflict")
        return {"existing": True}
    _receipt(con, "rank1_thr", tx_id, {**p["body"], "operator": operator}, now)
    return {"existing": False}


def is_settled(con, now):
    """Fail closed for missing, altered, incomplete or stale award evidence."""
    try:
        _, plan = _approved(con)
        _check_evidence(con, plan, now)
        proof = con.execute("SELECT * FROM earn_contest_funding_proofs WHERE sha256=?",
                            (plan["funding_proof_sha256"],)).fetchone()
        if (not proof or digest(json.loads(proof["envelope_json"])) != plan["funding_proof_sha256"] or
            hashlib.sha256(bytes.fromhex(proof["public_key_hex"])).hexdigest() != plan["attestor_key_sha256"]):
            return False
        if _funding(con, plan["treasury_id"], plan["treasury_wallet"]) < 0:
            return False
        rows = con.execute("""SELECT * FROM earn_funded_award_receipts WHERE campaign_id=?""",
                           (_LEADERBOARD_CAMPAIGN,)).fetchall()
        receipts = {}
        for r in rows:
            body = json.loads(r["receipt_json"])
            if (digest(body) != r["sha256"] or body["reference"] != r["reference"] or
                body["plan_sha256"] != digest(plan) or body["campaign_id"] != _LEADERBOARD_CAMPAIGN or
                body["kind"] != r["kind"] or body["policy"] != POLICY):
                return False
            receipts[r["kind"]] = body
        for w in plan["winners"][1:]:
            r = receipts.get("rank" + str(w["rank"]) + "_thc")
            if not r or r["recipient"] != w["earn_user_id"] or r["treasury"] != plan["treasury_id"]:
                return False
            credit = con.execute("SELECT * FROM thc_ledger WHERE entry_id=?", (r["reference"],)).fetchone()
            debit = con.execute("""SELECT * FROM earn_thc_debits
                WHERE source='funded_contest' AND source_ref=?""", (r["debit_ref"],)).fetchone()
            if (not credit or credit["earn_user_id"] != w["earn_user_id"] or
                credit["source"] != SOURCE or credit["state"] not in ("payable", "paid") or
                _amount(credit["amount"]) != 5000 or credit["settlement_ref"] != r["debit_ref"] or
                not debit or debit["earn_user_id"] != plan["treasury_id"] or _amount(debit["amount"]) != 5000):
                return False
        thr = receipts.get("rank1_thr")
        if not thr or thr["recipient"] != plan["winners"][0]["earn_user_id"]:
            return False
        claim = con.execute("SELECT * FROM earn_contest_thr_claims WHERE campaign_id=?",
                            (_LEADERBOARD_CAMPAIGN,)).fetchone()
        if not claim or digest(json.loads(claim["claim_json"])) != claim["sha256"] or thr["claim_sha256"] != claim["sha256"]:
            return False
        link = _link(con, thr["recipient"])
        if not link or link["wallet_address"] != thr["wallet_address"]:
            return False
        claim_body = json.loads(claim["claim_json"])
        if (claim_body["wallet"] != link or claim_body["recipient"] != thr["recipient"] or
            claim_body["treasury"] != plan["treasury_wallet"] or thr["amount"] != "1"):
            return False
        if plan["sponsor_unlock"]:
            r = receipts.get("rank1_sponsorship")
            if not r:
                return False
            pledge = con.execute("SELECT * FROM earn_wallet_unlock_pledges WHERE pledge_id=?",
                                 (r["reference"],)).fetchone()
            if (not pledge or pledge["status"] != "settled" or
                pledge["wallet_address"] != link["wallet_address"] or
                pledge["earn_user_id"] != thr["recipient"] or
                pledge["pledge_kind"] != "sponsored" or not pledge["wallet_creation_ref"]):
                return False
            reservation = con.execute("SELECT * FROM earn_thc_reservations WHERE reservation_id=?",
                                      (pledge["reservation_id"],)).fetchone()
            if (not reservation or reservation["state"] != "settled" or
                reservation["earn_user_id"] != plan["treasury_id"] or
                _amount(reservation["amount"]) != EarnAccountStore._WALLET_UNLOCK_THC):
                return False
        return True
    except (ValueError, KeyError, TypeError, IndexError, sqlite3.Error):
        return False
