"""One-time, manually attested Pythia Earn bootstrap credit.

This records an internal THC credit for the configured Pythia service account.
It does not transfer or lock THR, credit human accounts, or touch staking.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Any

THC_UNIT = Decimal("0.000001")
THR_UNIT = Decimal("0.000001")
BOOTSTRAP_CREDIT_ID = "pythia-earn-bootstrap-first-cycle-v1"
BOOTSTRAP_AMOUNT_THC = Decimal("100000.000000")
MIN_CONFIRMED_RESERVE_THR = Decimal("100.000000")
BOOTSTRAP_SOURCE = "pythia_internal_bootstrap"
BOOTSTRAP_POLICY = "pythia-internal-bootstrap-v1"
AUTH_DOMAIN = "thronos/earn/pythia-bootstrap-credit/v1"
MAX_AUTH_TTL_SECONDS = 900
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_THR_ADDRESS_RE = re.compile(r"^THR[0-9A-F]{40}$")
_REF_RE = re.compile(r"^[A-Za-z0-9:_-]{1,200}$")


class InternalCreditError(ValueError):
    """Stable error code for a blocked internal Earn credit."""


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise InternalCreditError("internal_credit_authorization_invalid") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _amount(value: Any, unit: Decimal, *, positive: bool = True) -> Decimal:
    try:
        amount = Decimal(str(value))
        if (not amount.is_finite() or amount != amount.quantize(unit)
                or (amount <= 0 if positive else amount < 0)):
            raise ValueError
        return amount
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InternalCreditError("internal_credit_amount_invalid") from exc


def _transaction(con: sqlite3.Connection) -> None:
    if not con.in_transaction:
        raise InternalCreditError("transaction_required")


def _operator(value: str) -> str:
    if not value or len(value) > 80 or not all(
        c.isascii() and (c.isalnum() or c in "-_.") for c in value
    ):
        raise InternalCreditError("invalid_operator")
    return value


def _verify_authorization(
    envelope: Any,
    *,
    now: int,
    earn_user_id: str,
    treasury_wallet: str,
    service_wallet: str,
    reserve_wallet: str,
    allow_expired: bool = False,
) -> tuple[dict[str, Any], str, str]:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise InternalCreditError("internal_credit_crypto_unavailable") from None

    try:
        payload = envelope["payload"]
        signature = bytes.fromhex(envelope["signature"])
        public_key_hex = os.environ["EARN_TREASURY_ATTESTOR_ED25519_PUBKEY"].strip()
        public_key = bytes.fromhex(public_key_hex)
        if not isinstance(payload, dict) or set(payload) != {
            "domain", "credit_id", "earn_user_id", "treasury_wallet",
            "service_wallet", "reserve_wallet", "amount_thc",
            "reserved_thr_amount", "reserve_tx_id", "reserve_evidence_sha256",
            "issued_at", "expires_at",
        }:
            raise ValueError
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            signature, _canonical(payload),
        )
        amount = _amount(payload["amount_thc"], THC_UNIT)
        reserved_thr = _amount(payload["reserved_thr_amount"], THR_UNIT)
        if (
            payload["domain"] != AUTH_DOMAIN
            or payload["credit_id"] != BOOTSTRAP_CREDIT_ID
            or payload["earn_user_id"] != earn_user_id
            or str(payload["treasury_wallet"]).strip().upper() != treasury_wallet.upper()
            or str(payload["service_wallet"]).strip().upper() != service_wallet.upper()
            or str(payload["reserve_wallet"]).strip().upper() != service_wallet.upper()
            or reserve_wallet.upper() != service_wallet.upper()
            or service_wallet.upper() == treasury_wallet.upper()
            or amount != BOOTSTRAP_AMOUNT_THC
            or reserved_thr < MIN_CONFIRMED_RESERVE_THR
            or not isinstance(payload["reserve_tx_id"], str)
            or not _REF_RE.fullmatch(payload["reserve_tx_id"])
            or not isinstance(payload["reserve_evidence_sha256"], str)
            or not _DIGEST_RE.fullmatch(payload["reserve_evidence_sha256"])
            or type(payload["issued_at"]) is not int
            or type(payload["expires_at"]) is not int
            or payload["expires_at"] <= payload["issued_at"]
            or payload["expires_at"] - payload["issued_at"] > MAX_AUTH_TTL_SECONDS
        ):
            raise ValueError
        if not _THR_ADDRESS_RE.fullmatch(treasury_wallet.upper()):
            raise ValueError
        if (not _THR_ADDRESS_RE.fullmatch(service_wallet.upper())
                or not _THR_ADDRESS_RE.fullmatch(reserve_wallet.upper())):
            raise ValueError
        if not allow_expired and not payload["issued_at"] <= now < payload["expires_at"]:
            raise ValueError
        if allow_expired and payload["issued_at"] > now:
            raise ValueError
        key_digest = hashlib.sha256(public_key).hexdigest()
        return payload, _digest(envelope), key_digest
    except (KeyError, TypeError, ValueError, InvalidSignature):
        raise InternalCreditError("internal_credit_authorization_invalid") from None


def _table(con: sqlite3.Connection, name: str) -> bool:
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,),
    ).fetchone() is not None


def _verify_service_identity(
    con: sqlite3.Connection, earn_user_id: str, service_wallet: str,
) -> None:
    account = con.execute(
        "SELECT account_kind FROM earn_accounts WHERE earn_user_id=?",
        (earn_user_id,),
    ).fetchone()
    if not account or account["account_kind"] != "service":
        raise InternalCreditError("pythia_earn_service_account_required")
    if not _table(con, "earn_wallet_links"):
        raise InternalCreditError("pythia_service_wallet_link_unverified")
    link = con.execute(
        "SELECT wallet_address,public_key FROM earn_wallet_links WHERE earn_user_id=?",
        (earn_user_id,),
    ).fetchone()
    if (not link or not link["wallet_address"] or not link["public_key"]
            or str(link["wallet_address"]).strip().upper() != service_wallet.upper()):
        raise InternalCreditError("pythia_service_wallet_link_unverified")
    if _table(con, "earn_dormancy_status"):
        dormant = con.execute(
            "SELECT is_dormant FROM earn_dormancy_status WHERE earn_user_id=?",
            (earn_user_id,),
        ).fetchone()
        if dormant and dormant["is_dormant"]:
            raise InternalCreditError("pythia_earn_service_account_dormant")


def _schema(con: sqlite3.Connection) -> None:
    _transaction(con)
    if (not _table(con, "thc_ledger") or not _table(con, "earn_accounts")
            or not _table(con, "thc_ledger_audit")):
        raise InternalCreditError("earn_ledger_unavailable")
    con.execute("""CREATE TABLE IF NOT EXISTS earn_internal_credit_authorizations (
        credit_id TEXT PRIMARY KEY,
        entry_id TEXT NOT NULL UNIQUE REFERENCES thc_ledger(entry_id),
        earn_user_id TEXT NOT NULL REFERENCES earn_accounts(earn_user_id),
        amount TEXT NOT NULL,
        authorization_json TEXT NOT NULL,
        authorization_sha256 TEXT NOT NULL UNIQUE,
        attestor_key_sha256 TEXT NOT NULL,
        reserve_wallet TEXT NOT NULL,
        reserved_thr_amount TEXT NOT NULL,
        reserve_tx_id TEXT NOT NULL,
        reserve_evidence_sha256 TEXT NOT NULL,
        operator_label TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""")
    for action in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS earn_internal_credit_authorizations_no_{action.lower()}
            BEFORE {action} ON earn_internal_credit_authorizations
            BEGIN SELECT RAISE(ABORT,'immutable_internal_credit_authorization'); END""")


def preview_bootstrap_credit(
    con: sqlite3.Connection,
    *,
    now: int,
    earn_user_id: str,
    treasury_wallet: str,
    service_wallet: str,
    reserve_wallet: str,
    authorization: Any,
) -> dict[str, Any]:
    blockers: list[str] = []
    payload: dict[str, Any] | None = None
    authorization_sha256 = ""
    attestor_key_sha256 = ""
    try:
        payload, authorization_sha256, attestor_key_sha256 = _verify_authorization(
            authorization, now=now, earn_user_id=earn_user_id,
            treasury_wallet=treasury_wallet, service_wallet=service_wallet,
            reserve_wallet=reserve_wallet,
        )
        _verify_service_identity(con, earn_user_id, service_wallet)
    except InternalCreditError as exc:
        blockers.append(str(exc))

    if not _table(con, "thc_ledger") or not _table(con, "earn_accounts"):
        blockers.append("earn_ledger_unavailable")
    if payload is not None and _table(con, "earn_internal_credit_authorizations"):
        existing = con.execute(
            """SELECT a.authorization_sha256,a.amount,a.earn_user_id,l.source,l.source_ref,
                      l.amount AS ledger_amount,l.state
               FROM earn_internal_credit_authorizations a
               JOIN thc_ledger l ON l.entry_id=a.entry_id
               WHERE a.credit_id=?""",
            (BOOTSTRAP_CREDIT_ID,),
        ).fetchone()
        if existing and not (
            existing["authorization_sha256"] == authorization_sha256
            and existing["earn_user_id"] == earn_user_id
            and Decimal(existing["amount"]) == BOOTSTRAP_AMOUNT_THC
            and existing["source"] == BOOTSTRAP_SOURCE
            and existing["source_ref"] == BOOTSTRAP_CREDIT_ID
            and Decimal(existing["ledger_amount"]) == BOOTSTRAP_AMOUNT_THC
        ):
            blockers.append("internal_credit_idempotency_conflict")
        collision = con.execute(
            "SELECT 1 FROM thc_ledger WHERE source=? AND source_ref=?",
            (BOOTSTRAP_SOURCE, BOOTSTRAP_CREDIT_ID),
        ).fetchone()
        if collision and not existing:
            blockers.append("internal_credit_ledger_collision")

    plan = {
        "policy": BOOTSTRAP_POLICY,
        "credit_id": BOOTSTRAP_CREDIT_ID,
        "earn_user_id": earn_user_id,
        "treasury_wallet": treasury_wallet.upper(),
        "service_wallet": service_wallet.upper(),
        "reserve_wallet": reserve_wallet.upper(),
        "amount_thc": str(BOOTSTRAP_AMOUNT_THC),
        "reserved_thr_amount": payload.get("reserved_thr_amount") if payload else None,
        "reserve_tx_id": payload.get("reserve_tx_id") if payload else None,
        "reserve_evidence_sha256": payload.get("reserve_evidence_sha256") if payload else None,
        "authorization_sha256": authorization_sha256 or None,
        "attestor_key_sha256": attestor_key_sha256 or None,
        "side_effects": False,
    }
    return {
        "status": "blocked" if blockers else "already_credited" if (
            _table(con, "earn_internal_credit_authorizations")
            and con.execute(
                "SELECT 1 FROM earn_internal_credit_authorizations WHERE credit_id=?",
                (BOOTSTRAP_CREDIT_ID,),
            ).fetchone()
        ) else "ready_for_manual_credit",
        "blockers": sorted(set(blockers)),
        "plan": plan,
        "sha256": _digest(plan),
        "internal_credit_authorized": False,
        "side_effects": False,
    }


def apply_bootstrap_credit(
    con: sqlite3.Connection,
    *,
    now: int,
    earn_user_id: str,
    treasury_wallet: str,
    service_wallet: str,
    reserve_wallet: str,
    authorization: Any,
    expected_sha256: str,
    operator: str,
    confirm_internal_credit: bool = False,
) -> dict[str, Any]:
    _transaction(con)
    _schema(con)
    operator = _operator(operator)
    if not confirm_internal_credit:
        raise InternalCreditError("internal_credit_operator_confirmation_required")

    payload, authorization_sha256, attestor_key_sha256 = _verify_authorization(
        authorization, now=now, earn_user_id=earn_user_id,
        treasury_wallet=treasury_wallet, service_wallet=service_wallet,
            reserve_wallet=reserve_wallet,
        allow_expired=True,
    )
    existing = con.execute(
        """SELECT a.authorization_sha256,a.entry_id,a.amount,a.earn_user_id,
                  l.source,l.source_ref,l.amount AS ledger_amount
           FROM earn_internal_credit_authorizations a
           JOIN thc_ledger l ON l.entry_id=a.entry_id
           WHERE a.credit_id=?""",
        (BOOTSTRAP_CREDIT_ID,),
    ).fetchone()
    if existing:
        if (
            existing["authorization_sha256"] != authorization_sha256
            or existing["earn_user_id"] != earn_user_id
            or Decimal(existing["amount"]) != BOOTSTRAP_AMOUNT_THC
            or existing["source"] != BOOTSTRAP_SOURCE
            or existing["source_ref"] != BOOTSTRAP_CREDIT_ID
            or Decimal(existing["ledger_amount"]) != BOOTSTRAP_AMOUNT_THC
        ):
            raise InternalCreditError("internal_credit_idempotency_conflict")
        return {
            "existing": True,
            "credit_id": BOOTSTRAP_CREDIT_ID,
            "entry_id": existing["entry_id"],
            "amount_thc": str(BOOTSTRAP_AMOUNT_THC),
            "authorization_sha256": authorization_sha256,
        }

    # New writes must use a live authorization. Expired envelopes are accepted
    # only above for a byte-for-byte idempotent retry of an existing credit.
    payload, authorization_sha256, attestor_key_sha256 = _verify_authorization(
        authorization, now=now, earn_user_id=earn_user_id,
        treasury_wallet=treasury_wallet, service_wallet=service_wallet,
            reserve_wallet=reserve_wallet,
    )
    plan = preview_bootstrap_credit(
        con, now=now, earn_user_id=earn_user_id,
        treasury_wallet=treasury_wallet, service_wallet=service_wallet,
            reserve_wallet=reserve_wallet,
        authorization=authorization,
    )
    if not hmac.compare_digest(str(expected_sha256), plan["sha256"]):
        raise InternalCreditError("approval_changed")
    if plan["blockers"]:
        raise InternalCreditError(plan["blockers"][0])
    _verify_service_identity(con, earn_user_id, service_wallet)

    collision = con.execute(
        "SELECT entry_id FROM thc_ledger WHERE source=? AND source_ref=?",
        (BOOTSTRAP_SOURCE, BOOTSTRAP_CREDIT_ID),
    ).fetchone()
    if collision:
        raise InternalCreditError("internal_credit_ledger_collision")

    entry_id = "thc_" + secrets.token_urlsafe(18)
    evidence = {
        "policy": BOOTSTRAP_POLICY,
        "credit_id": BOOTSTRAP_CREDIT_ID,
        "reserve_evidence_sha256": payload["reserve_evidence_sha256"],
        "reserve_tx_id": payload["reserve_tx_id"],
        "operator": operator,
    }
    con.execute("""INSERT INTO thc_ledger
        (entry_id,earn_user_id,source,source_ref,amount,state,note,created_at,updated_at)
        VALUES (?,?,?,?,?,'confirmed',?,?,?)""",
        (entry_id, earn_user_id, BOOTSTRAP_SOURCE, BOOTSTRAP_CREDIT_ID,
         str(BOOTSTRAP_AMOUNT_THC), "Manually attested Pythia Earn bootstrap",
         now, now))
    con.execute("""INSERT INTO earn_internal_credit_authorizations
        (credit_id,entry_id,earn_user_id,amount,authorization_json,
         authorization_sha256,attestor_key_sha256,reserve_wallet,reserved_thr_amount,
         reserve_tx_id,
         reserve_evidence_sha256,operator_label,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (BOOTSTRAP_CREDIT_ID, entry_id, earn_user_id, str(BOOTSTRAP_AMOUNT_THC),
         json.dumps(authorization, sort_keys=True, separators=(",", ":")),
         authorization_sha256, attestor_key_sha256, reserve_wallet.upper(),
         payload["reserved_thr_amount"], payload["reserve_tx_id"],
         payload["reserve_evidence_sha256"],
         operator, now))
    con.execute("""INSERT INTO thc_ledger_audit
        (audit_id,entry_id,event_ref,event_type,state,provider_status,occurred_at,details)
        VALUES (?,?,?,'internal_credit_issued','confirmed',NULL,?,?)""",
        ("audit_" + secrets.token_urlsafe(18), entry_id,
         "internal-credit:" + BOOTSTRAP_CREDIT_ID, now,
         json.dumps(evidence, sort_keys=True)))
    return {
        "existing": False,
        "credit_id": BOOTSTRAP_CREDIT_ID,
        "entry_id": entry_id,
        "amount_thc": str(BOOTSTRAP_AMOUNT_THC),
        "authorization_sha256": authorization_sha256,
        "reserve_evidence_sha256": payload["reserve_evidence_sha256"],
    }


def authorized_internal_credit_total(
    con: sqlite3.Connection,
    *,
    earn_user_id: str,
    treasury_wallet: str,
    service_wallet: str,
    reserve_wallet: str,
    now: int,
) -> Decimal:
    """Versioned classifier: count only signed Pythia bootstrap issuance rows."""
    if not _table(con, "earn_internal_credit_authorizations"):
        return Decimal(0)
    _verify_service_identity(con, earn_user_id, service_wallet)
    rows = con.execute("""SELECT a.credit_id,a.entry_id,a.earn_user_id,a.amount,
            a.authorization_json,a.authorization_sha256,a.attestor_key_sha256,
            a.reserve_wallet,a.reserved_thr_amount,a.reserve_tx_id,a.reserve_evidence_sha256,
            l.source,l.source_ref,l.amount AS ledger_amount,l.state,l.earn_user_id AS ledger_user
        FROM earn_internal_credit_authorizations a
        JOIN thc_ledger l ON l.entry_id=a.entry_id
        WHERE a.earn_user_id=?""", (earn_user_id,)).fetchall()
    total = Decimal(0)
    for row in rows:
        try:
            envelope = json.loads(row["authorization_json"])
            payload, auth_sha, key_sha = _verify_authorization(
                envelope, now=now, earn_user_id=earn_user_id,
                treasury_wallet=treasury_wallet, service_wallet=service_wallet,
            reserve_wallet=reserve_wallet,
                allow_expired=True,
            )
            if (
                row["credit_id"] != BOOTSTRAP_CREDIT_ID
                or row["entry_id"] == ""
                or row["earn_user_id"] != earn_user_id
                or row["ledger_user"] != earn_user_id
                or row["source"] != BOOTSTRAP_SOURCE
                or row["source_ref"] != BOOTSTRAP_CREDIT_ID
                or Decimal(row["amount"]) != BOOTSTRAP_AMOUNT_THC
                or Decimal(row["ledger_amount"]) != BOOTSTRAP_AMOUNT_THC
                or row["authorization_sha256"] != auth_sha
                or row["attestor_key_sha256"] != key_sha
                or row["reserve_wallet"] != reserve_wallet.upper()
                or row["reserve_tx_id"] != payload["reserve_tx_id"]
                or Decimal(row["reserved_thr_amount"]) != Decimal(payload["reserved_thr_amount"])
                or row["reserve_evidence_sha256"] != payload["reserve_evidence_sha256"]
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise InternalCreditError("internal_credit_ledger_evidence_invalid") from None
        if row["state"] in ("confirmed", "payable"):
            total += BOOTSTRAP_AMOUNT_THC
        elif row["state"] not in ("reversed", "pending"):
            raise InternalCreditError("internal_credit_ledger_state_invalid")
    return total
