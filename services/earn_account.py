Warning: truncated output (original token count: 90986)
Total output lines: 8105

"""
Thronos Earn — Account-First Beta

Email/password Earn Account with:
  - PBKDF2-SHA256 password hashing
  - Bearer-token sessions with rotation
  - Login rate limiting (5 attempts / 15 min, 30 min lockout)
  - Server-side CPX ext_user_id (HMAC from earn_user_id)
  - Dedicated THC reward ledger (pending → confirmed → payable → paid/reversed)
  - CPX receipt storage with idempotent postback handling
  - Balance excludes pending entries

No wallet required. No auto-mint. No BTC payout. No L2E/THR mixing.
"""
from __future__ import annotations

import hashlib
import ipaddress
import calendar
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlencode, urlsplit

_THC_SCALE = Decimal("0.000001")
_BTC_EXTERNAL_CASHOUT_MIN_THC = Decimal("100000.000000")
_BTC_EXTERNAL_FEE_BPS_MIN = 800
_BTC_EXTERNAL_FEE_BPS_MAX = 1800
_BTC_ADDRESS_RE = re.compile(
    r"^(?:1[a-km-zA-HJ-NP-Z1-9]{25,34}|3[a-km-zA-HJ-NP-Z1-9]{25,34}|bc1[a-zA-HJ-NP-Z0-9]{25,90})$"
)
_STAKING_FEE_BPS = 9  # Owner-approved 0.09% per stake/unstake, 2026-11-10.
_STAKING_FEE_POLICY = "earn-stake-fee-v1"
_STAKING_FEE_RESERVE = "pythia_thc_staking_fee_reserve"
_THC_STAKE_TERMS = {"flex": 0, "six_months": 6, "one_year": 12}
_THC_FLEX_ILLUSTRATIVE_APY_BPS = 300  # Model only; no rewards accrue or become payable here.


def _stake_unlock_at(staked_at: int, term: str) -> int | None:
    """Fixed terms mature on the same UTC clock time after calendar months."""
    if term not in _THC_STAKE_TERMS:
        raise EarnError("invalid_stake_term")
    months = _THC_STAKE_TERMS[term]
    if not months:
        return None
    start = datetime.fromtimestamp(staked_at, timezone.utc)
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return int(start.replace(
        year=year, month=month + 1,
        day=min(start.day, calendar.monthrange(year, month + 1)[1]),
    ).timestamp())
# First authorized 30-day beta cycle: Athens midnight, end exclusive. Fixed
# boundaries survive deploys/restarts; a new cycle requires a separate release.
_LEADERBOARD_START = int(datetime.fromisoformat("2026-11-05T00:00:00+02:00").timestamp())
_LEADERBOARD_END = _LEADERBOARD_START + 30 * 86400
_LEADERBOARD_CAMPAIGN = "earn-beta-2026-11-05"
_EARN_HOLD_SECONDS = 7 * 86400
_EARN_HOLD_POLICY = "earn-seven-day-v1"
_DORMANCY_INACTIVITY_DAYS = 32
_DORMANCY_REACTIVATION_DAYS = 7
_DORMANCY_POLICY_VERSION = "dormancy-v1"
_DORMANCY_EFFECTIVE_AFTER = int(datetime.fromisoformat("2026-12-05T00:00:00+02:00").timestamp())
_VERIFIED_PROVIDER_RECEIPT_SQL = """(
                       (l.source IN ('cpx_survey', 'cpx') AND EXISTS (
                         SELECT 1 FROM cpx_receipts r WHERE r.trans_id=l.source_ref
                         AND r.earn_user_id=l.earn_user_id AND r.thc_entry_id=l.entry_id AND r.status=1))
                       OR (l.source='bitcotasks' AND EXISTS (
                         SELECT 1 FROM bitcotasks_receipts r WHERE r.trans_id=l.source_ref
                         AND r.earn_user_id=l.earn_user_id AND r.thc_entry_id=l.entry_id AND r.status=1))
                       OR (l.source='pure' AND EXISTS (
                         SELECT 1 FROM pure_receipts r WHERE r.trans_id=l.source_ref
                         AND r.earn_user_id=l.earn_user_id AND r.thc_entry_id=l.entry_id AND r.status=1))
                       OR (l.source='timewall' AND EXISTS (
                         SELECT 1 FROM timewall_receipts r WHERE r.event_id=l.source_ref
                         AND r.earn_user_id=l.earn_user_id AND r.thc_entry_id=l.entry_id))
                     )"""
_CLEARANCE_DAYS = int(os.getenv("EARN_CLEARANCE_DAYS", "7"))

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
_MIN_PASSWORD_LEN = 8
_MAX_PASSWORD_LEN = 128
_MAX_EMAIL_LEN = 254
_PBKDF2_ITERATIONS = 260_000
# Earn is an account product, not a one-page form.  The durable server-side
# session lets the same account move between /earn and /courses until it
# explicitly signs out.  Tokens remain revocable because only their hashes
# are stored in SQLite.
_SESSION_TTL = max(900, min(int(os.getenv("EARN_SESSION_TTL_SECONDS", str(30 * 24 * 60 * 60))), 90 * 24 * 60 * 60))
_SESSION_COOKIE = "thr_earn_session"
_RATE_WINDOW = 900
_RATE_MAX_ATTEMPTS = 5
_RATE_LOCKOUT = 1800
_WALLET_CHALLENGE_TTL = 300
_ESCROW_INTENT_TTL = 300
_WALLETLESS_SPEND_CAP_PER_DAY = Decimal("5000.000000")
_WALLETLESS_RATE_LIMIT_PER_HOUR = 10
_VIP_CREDIT_MILESTONE_THC = Decimal("1000.000000")
_VIP_CREDIT_RATE_BPS = 50  # 0.5% per completed 1000 THC spent

_AD_PRICING_DEFAULTS = {
    "cpm": {"min_bid": "0.100000", "max_bid": "50.000000", "default_bid": "1.000000"},
    "cpc": {"min_bid": "0.500000", "max_bid": "100.000000", "default_bid": "2.000000"},
}

_AD_PLACEMENT_RE = re.compile(r"^[a-z][a-z0-9_]{2,79}$")
_AD_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_AD_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
_AD_SCRIPT_MARKERS = (
    "<script", "javascript:", "data:text/html", "onerror=", "onload=",
    "%3cscript", "&#60;script",
)


def _ad_public_https_url(value: str, *, image: bool = False) -> tuple[bool, str]:
    """Validate a public HTTPS creative URL without resolving or fetching it."""
    raw = str(value or "").strip()
    if not raw or len(raw) > 2048:
        return False, "url_length"
    decoded = unquote(raw).lower()
    if any(marker in decoded for marker in _AD_SCRIPT_MARKERS):
        return False, "script_payload"
    try:
        parsed = urlsplit(raw)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            return False, "https_required"
        if parsed.username or parsed.password:
            return False, "url_credentials_forbidden"
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return False, "private_target"
        blocked = {
            item.strip().rstrip(".").lower()
            for item in os.getenv("EARN_AD_BLOCKED_DOMAINS", "").split(",")
            if item.strip()
        }
        if any(host == domain or host.endswith("." + domain) for domain in blocked):
            return False, "blocked_domain"
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            return False, "private_target"
        if image:
            suffix = Path(parsed.path).suffix.lower()
            if suffix not in _AD_IMAGE_EXTENSIONS:
                return False, "unsupported_asset_format"
    except (ValueError, UnicodeError):
        return False, "invalid_url"
    return True, ""


def _wallet_unlock_enabled() -> bool:
    """Keep the Earn-to-wallet pledge flow closed until its device UX is released.

    This is deliberately read at request time so an operator can enable the
    staged feature with an environment change after device QA, without a code
    path that ever manufactures or receives wallet private material.
    """
    return os.getenv("EARN_WALLET_UNLOCK_ENABLED", "0") == "1"

_THC_TRANSITIONS = {
    "pending":   {"confirmed", "reversed"},
    "confirmed": {"payable", "reversed"},
    "payable":   {"paid", "reversed"},
    "paid":      {"reversed"},
    "reversed":  set(),
}


class EarnError(ValueError):
    pass


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(32)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2:sha256:{_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if len(parts) != 3:
            return False
        header, salt_hex, dk_hex = parts
        iterations = int(header.rsplit(":", 1)[1])
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations,
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _validate_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not email or len(email) > _MAX_EMAIL_LEN or not _EMAIL_RE.match(email):
        raise EarnError("invalid_email")
    return email


def _validate_password(password: str) -> str:
    if not password or len(password) < _MIN_PASSWORD_LEN:
        raise EarnError("password_too_short")
    if len(password) > _MAX_PASSWORD_LEN:
        raise EarnError("password_too_long")
    return password


class EarnAccountStore:
    """SQLite-backed account-first Earn store."""

    def __init__(self, db_path: str, identity_key: str, settlement_adapter=None):
        if not identity_key or identity_key == "CHANGE_ME":
            raise EarnError("earn_identity_key_not_configured")
        self.db_path = db_path
        self._identity_key = identity_key.encode("utf-8")
        self._settlement_adapter = settlement_adapter
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _tx(self):
        con = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("PRAGMA journal_mode = WAL")
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def _init_db(self) -> None:
        con = sqlite3.connect(self.db_path, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            con.executescript("""
                PRAGMA journal_mode = WAL;
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS earn_accounts (
                    earn_user_id    TEXT PRIMARY KEY,
                    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash   TEXT NOT NULL,
                    email_verified  INTEGER NOT NULL DEFAULT 0,
                    email_verified_at TEXT,
                    account_kind    TEXT NOT NULL DEFAULT 'human',
                    cpx_ext_user_id TEXT NOT NULL UNIQUE,
                    created_at      INTEGER NOT NULL,
                    updated_at      INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS earn_sessions (
                    token_hash      TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    expires_at      INTEGER NOT NULL,
                    created_at      INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_earn_sessions_user
                    ON earn_sessions(earn_user_id);

                CREATE TABLE IF NOT EXISTS earn_login_attempts (
                    attempt_key     TEXT PRIMARY KEY,
                    attempts        INTEGER NOT NULL DEFAULT 0,
                    window_start    INTEGER NOT NULL,
                    locked_until    INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS thc_ledger (
                    entry_id        TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    source          TEXT NOT NULL,
                    source_ref      TEXT NOT NULL,
                    amount          TEXT NOT NULL,
                    state           TEXT NOT NULL DEFAULT 'pending',
                    note            TEXT NOT NULL DEFAULT '',
                    settlement_ref  TEXT,
                    -- These fields describe only provider-originated reward
                    -- evidence.  They never calculate clearance locally.
                    provider_status TEXT,
                    received_at     INTEGER,
                    estimated_clearance_at INTEGER,
                    cleared_at      INTEGER,
                    reversal_reason TEXT,
                    created_at      INTEGER NOT NULL,
                    updated_at      INTEGER NOT NULL,
                    UNIQUE(source, source_ref)
                );

                CREATE INDEX IF NOT EXISTS idx_thc_ledger_user
                    ON thc_ledger(earn_user_id, created_at DESC);

                -- An append-only, deduplicated audit trail for provider
                -- clearance/reversal events.  It is deliberately separate
                -- from the balance projection in thc_ledger: a verified
                -- transition updates the original entry, never creates a
                -- second credit.
                CREATE TABLE IF NOT EXISTS thc_ledger_audit (
                    audit_id        TEXT PRIMARY KEY,
                    entry_id        TEXT NOT NULL
                        REFERENCES thc_ledger(entry_id),
                    event_ref       TEXT NOT NULL,
                    event_type      TEXT NOT NULL,
                    state           TEXT NOT NULL,
                    provider_status TEXT,
                    occurred_at     INTEGER NOT NULL,
                    details         TEXT NOT NULL DEFAULT '',
                    UNIQUE(entry_id, event_ref)
                );

                CREATE INDEX IF NOT EXISTS idx_thc_ledger_audit_entry
                    ON thc_ledger_audit(entry_id, occurred_at ASC);

                CREATE TABLE IF NOT EXISTS cpx_receipts (
                    trans_id        TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    status          INTEGER NOT NULL,
                    amount_local    TEXT NOT NULL,
                    amount_usd      TEXT,
                    offer_id        TEXT,
                    thc_entry_id    TEXT,
                    received_at     INTEGER NOT NULL,
                    payload         TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_cpx_receipts_user
                    ON cpx_receipts(earn_user_id);

                -- Provider-specific public identifiers are short, stable and
                -- opaque.  They never expose an email or a wallet address.
                CREATE TABLE IF NOT EXISTS earn_provider_identities (
                    provider        TEXT NOT NULL,
                    provider_user_id TEXT NOT NULL,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    created_at      INTEGER NOT NULL,
                    PRIMARY KEY (provider, provider_user_id),
                    UNIQUE (provider, earn_user_id)
                );

                CREATE TABLE IF NOT EXISTS bitcotasks_receipts (
                    trans_id        TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    status          INTEGER NOT NULL,
                    amount_thc      TEXT NOT NULL,
                    payout_usd      TEXT,
                    offer_name      TEXT,
                    offer_type      TEXT,
                    thc_entry_id    TEXT,
                    received_at     INTEGER NOT NULL,
                    payload         TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_bitcotasks_receipts_user
                    ON bitcotasks_receipts(earn_user_id);

                CREATE TABLE IF NOT EXISTS pure_receipts (
                    trans_id        TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    status          INTEGER NOT NULL,
                    amount_thc      TEXT NOT NULL,
                    payout_usd      TEXT,
                    survey_id       TEXT,
                    thc_entry_id    TEXT,
                    received_at     INTEGER NOT NULL,
                    payload         TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_pure_receipts_user
                    ON pure_receipts(earn_user_id);

                CREATE TABLE IF NOT EXISTS timewall_receipts (
                    event_id        TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    revenue_raw     TEXT NOT NULL,
                    amount_thc      TEXT NOT NULL,
                    event_type      TEXT,
                    reason          TEXT,
                    offer_name      TEXT,
                    offer_detail    TEXT,
                    thc_entry_id    TEXT,
                    received_at     INTEGER NOT NULL,
                    payload         TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_timewall_receipts_user
                    ON timewall_receipts(earn_user_id);

                -- Revenue attribution is a snapshot only: the referral cap
                -- is not a wallet credit, a funded reserve, or a payout.
                CREATE TABLE IF NOT EXISTS earn_timewall_revenue_allocations (
                    event_id TEXT PRIMARY KEY REFERENCES timewall_receipts(event_id),
                    provider_revenue_usd TEXT NOT NULL,
                    player_share_usd TEXT NOT NULL,
                    referral_cap_usd TEXT NOT NULL,
                    platform_before_referrals_usd TEXT NOT NULL,
                    platform_after_full_referrals_usd TEXT NOT NULL,
                    credited_player_thc TEXT NOT NULL,
                    conversion_multiplier TEXT NOT NULL,
                    conversion_allow_decimals INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending_reconciliation',
                    created_at INTEGER NOT NULL
                );

                -- A wallet link is a cryptographic identity binding, never a
                -- user-supplied address claim.  One wallet and one Earn
                -- account are intentionally a 1:1 relation for this beta.
                CREATE TABLE IF NOT EXISTS earn_wallet_links (
                    wallet_address TEXT PRIMARY KEY,
                    earn_user_id   TEXT NOT NULL UNIQUE
                        REFERENCES earn_accounts(earn_user_id),
                    public_key     TEXT NOT NULL,
                    linked_at      INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS earn_wallet_challenges (
                    challenge_id   TEXT PRIMARY KEY,
                    purpose        TEXT NOT NULL,
                    earn_user_id   TEXT
                        REFERENCES earn_accounts(earn_user_id),
                    wallet_address TEXT NOT NULL,
                    nonce          TEXT NOT NULL UNIQUE,
                    expires_at     INTEGER NOT NULL,
                    consumed_at    INTEGER
                );

                CREATE INDEX IF NOT EXISTS idx_earn_wallet_challenges_expiry
                    ON earn_wallet_challenges(expires_at);

                CREATE TABLE IF NOT EXISTS earn_staking_pools (
                    pool_id          TEXT PRIMARY KEY,
                    token            TEXT NOT NULL,
                    label            TEXT NOT NULL,
                    base_apy_bps     INTEGER NOT NULL,
                    boosted_apy_bps  INTEGER NOT NULL,
                    min_stake        TEXT NOT NULL,
                    status           TEXT NOT NULL DEFAULT 'active',
                    created_at       INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS earn_staking_positions (
                    position_id          TEXT PRIMARY KEY,
                    pool_id              TEXT NOT NULL
                        REFERENCES earn_staking_pools(pool_id),
                    earn_user_id         TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    wallet_address       TEXT NOT NULL,
                    amount               TEXT NOT NULL,
                    status               TEXT NOT NULL DEFAULT 'active',
                    staked_at            INTEGER NOT NULL,
                    unstake_requested_at INTEGER,
                    wallet_tx_id         TEXT,
                    idempotency_key      TEXT,
                    fee_policy_version   TEXT NOT NULL DEFAULT 'legacy_fee_free',
                    term                 TEXT NOT NULL DEFAULT 'flex',
                    unlock_at            INTEGER
                );

                CREATE TABLE IF NOT EXISTS earn_staking_fees (
                    position_id TEXT NOT NULL REFERENCES earn_staking_positions(position_id),
                    action TEXT NOT NULL CHECK (action IN ('stake', 'unstake')),
                    earn_user_id TEXT NOT NULL REFERENCES earn_accounts(earn_user_id),
                    token TEXT NOT NULL CHECK (token = 'THC'),
                    amount TEXT NOT NULL,
                    fee_bps INTEGER NOT NULL,
                    reserve_account TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (position_id, action)
                );

                CREATE INDEX IF NOT EXISTS idx_earn_staking_positions_user
                    ON earn_staking_positions(earn_user_id);

                -- Cross-service THC commitment ledger.  Reservations remain
                -- active until the consuming settlement updates the Earn ledger
                -- or an explicit failure releases them.  This protects the same
                -- cleared THC from concurrent stake/cashout/escrow flows.
                CREATE TABLE IF NOT EXISTS earn_thc_reservations (
                    reservation_id  TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    reservation_type TEXT NOT NULL CHECK (
                        reservation_type IN ('cashout', 'ad_escrow', 'wallet_settlement')
                    ),
                    amount          TEXT NOT NULL,
                    state           TEXT NOT NULL DEFAULT 'reserved' CHECK (
                        state IN ('reserved', 'settling', 'settled', 'released')
                    ),
                    source_ref      TEXT,
                    idempotency_key TEXT,
                    created_at      INTEGER NOT NULL,
                    updated_at      INTEGER NOT NULL,
                    released_at     INTEGER,
                    UNIQUE(earn_user_id, reservation_type, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_thc_reservations_active
                    ON earn_thc_reservations(earn_user_id, state);

                -- Immutable consumption entries. Reservations prevent
                -- concurrent use; debits record THC that actually left the
                -- user's available balance after a verified campaign charge.
                CREATE TABLE IF NOT EXISTS earn_thc_debits (
                    debit_id       TEXT PRIMARY KEY,
                    earn_user_id   TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    source         TEXT NOT NULL,
                    source_ref     TEXT NOT NULL,
                    campaign_id    TEXT,
                    amount         TEXT NOT NULL,
                    created_at     INTEGER NOT NULL,
                    UNIQUE(source, source_ref)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_thc_debits_user
                    ON earn_thc_debits(earn_user_id, created_at DESC);

                -- Wallet-unlock pledges use the same reservation ledger as
                -- cashout/staking protection. There is no public route here:
                -- wallet creation must later be coordinated with this state.
                CREATE TABLE IF NOT EXISTS earn_wallet_unlock_pledges (
                    pledge_id            TEXT PRIMARY KEY,
                    earn_user_id         TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    reservation_id       TEXT NOT NULL UNIQUE
                        REFERENCES earn_thc_reservations(reservation_id),
                    pledge_kind          TEXT NOT NULL CHECK (
                        pledge_kind IN ('standard', 'sponsored')
                    ),
                    total_thc            TEXT NOT NULL,
                    permanently_locked_thc TEXT NOT NULL,
                    burn_eligible_thc    TEXT NOT NULL,
                    status               TEXT NOT NULL DEFAULT 'reserved' CHECK (
                        status IN ('reserved', 'settled', 'released')
                    ),
                    wallet_address       TEXT,
                    wallet_creation_ref  TEXT,
                    idempotency_key      TEXT NOT NULL,
                    created_at           INTEGER NOT NULL,
                    settled_at           INTEGER,
                    released_at          INTEGER,
                    UNIQUE(earn_user_id, pledge_kind, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_wallet_unlock_pledges_user
                    ON earn_wallet_unlock_pledges(earn_user_id, created_at DESC);

                -- An external BTC withdrawal is a two-ledger operation:
                -- Earn reserves cleared THC first, then a separately managed
                -- broadcaster submits BTC.  The request can become settled
                -- only after the BTC node verifies the exact output.  There
                -- is deliberately no public "mark paid" shortcut.
                CREATE TABLE IF NOT EXISTS earn_external_btc_cashouts (
                    cashout_id        TEXT PRIMARY KEY,
                    earn_user_id      TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    reservation_id    TEXT NOT NULL UNIQUE
                        REFERENCES earn_thc_reservations(reservation_id),
                    btc_address       TEXT NOT NULL,
                    gross_thc         TEXT NOT NULL,
                    fee_bps           INTEGER NOT NULL,
                    fee_thc           TEXT NOT NULL,
                    net_thc           TEXT NOT NULL,
                    btc_amount_sat    INTEGER NOT NULL,
                    quote_ref         TEXT NOT NULL,
                    state             TEXT NOT NULL DEFAULT 'reserved' CHECK (
                        state IN ('reserved', 'settling', 'needs_reconciliation',
                                  'settled', 'released')
                    ),
                    btc_txid          TEXT,
                    verification_ref  TEXT,
                    idempotency_key   TEXT NOT NULL,
                    created_at        INTEGER NOT NULL,
                    updated_at        INTEGER NOT NULL,
                    settled_at        INTEGER,
                    released_at       INTEGER,
                    UNIQUE(earn_user_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_external_btc_cashouts_user
                    ON earn_external_btc_cashouts(earn_user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS earn_ads (
                    ad_id       TEXT PRIMARY KEY,
                    title       TEXT NOT NULL,
                    image_url   TEXT NOT NULL,
                    target_url  TEXT NOT NULL,
                    placement   TEXT NOT NULL DEFAULT 'earn',
                    priority    INTEGER NOT NULL DEFAULT 0,
                    status      TEXT NOT NULL DEFAULT 'active',
                    impressions INTEGER NOT NULL DEFAULT 0,
                    clicks      INTEGER NOT NULL DEFAULT 0,
                    created_at  INTEGER NOT NULL,
                    expires_at  INTEGER
                );

                CREATE TABLE IF NOT EXISTS earn_referrals (
                    referrer_id    TEXT NOT NULL,
                    referred_id    TEXT NOT NULL,
                    ref_code       TEXT NOT NULL,
                    created_at     INTEGER NOT NULL,
                    PRIMARY KEY (referred_id)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_referrals_referrer
                    ON earn_referrals(referrer_id);

                -- Referral rewards are separate, immutable allocations derived
                -- from an already-cleared provider reward.  The unique source
                -- entry/recipient/level key is the settlement idempotency key.
                -- Browser activity never writes this table.
                CREATE TABLE IF NOT EXISTS earn_referral_reward_allocations (
                    allocation_id       TEXT PRIMARY KEY,
                    source_entry_id     TEXT NOT NULL
                        REFERENCES thc_ledger(entry_id),
                    referrer_id         TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    referred_id         TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    level               INTEGER NOT NULL CHECK (level IN (1,2)),
                    policy_version      TEXT NOT NULL,
                    rate_bps            INTEGER NOT NULL,
                    loyalty_eligible    INTEGER NOT NULL DEFAULT 0,
                    amount              TEXT NOT NULL,
                    credit_entry_id     TEXT NOT NULL UNIQUE
                        REFERENCES thc_ledger(entry_id),
                    state               TEXT NOT NULL DEFAULT 'confirmed',
                    created_at          INTEGER NOT NULL,
                    reversed_at         INTEGER,
                    reversal_source_ref TEXT,
                    UNIQUE(source_entry_id, referrer_id, level)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_referral_rewards_referrer
                    ON earn_referral_reward_allocations(referrer_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_earn_referral_rewards_source
                    ON earn_referral_reward_allocations(source_entry_id);

                CREATE TABLE IF NOT EXISTS earn_ad_campaigns (
                    campaign_id    TEXT PRIMARY KEY,
                    advertiser_id  TEXT NOT NULL,
                    name           TEXT NOT NULL,
                    campaign_type  TEXT NOT NULL DEFAULT 'cpm',
                    bid_amount     TEXT NOT NULL DEFAULT '1.000000',
                    daily_budget   TEXT NOT NULL DEFAULT '0',
                    total_budget   TEXT NOT NULL DEFAULT '0',
                    country_targets TEXT DEFAULT '',
                    placement      TEXT NOT NULL DEFAULT 'earn',
                    status         TEXT NOT NULL DEFAULT 'draft',
                    policy_status  TEXT NOT NULL DEFAULT 'pending',
                    policy_reason  TEXT,
                    policy_checked_at INTEGER,
                    reject_reason  TEXT,
                    impressions    INTEGER NOT NULL DEFAULT 0,
                    clicks         INTEGER NOT NULL DEFAULT 0,
                    spent          TEXT NOT NULL DEFAULT '0.000000',
                    created_at     INTEGER NOT NULL,
                    updated_at     INTEGER NOT NULL,
                    starts_at      INTEGER,
                    ends_at        INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_campaigns_advertiser
                    ON earn_ad_campaigns(advertiser_id);
                CREATE INDEX IF NOT EXISTS idx_earn_ad_campaigns_status
                    ON earn_ad_campaigns(status);

                CREATE TABLE IF NOT EXISTS earn_ad_creatives (
                    creative_id  TEXT PRIMARY KEY,
                    campaign_id  TEXT NOT NULL
                        REFERENCES earn_ad_campaigns(campaign_id),
                    title        TEXT NOT NULL,
                    image_url    TEXT NOT NULL,
                    target_url   TEXT NOT NULL,
                    status       TEXT NOT NULL DEFAULT 'policy_check',
                    policy_checked_at INTEGER,
                    reject_reason TEXT,
                    created_at   INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_creatives_campaign
                    ON earn_ad_creatives(campaign_id);

                CREATE TABLE IF NOT EXISTS earn_ad_escrow (
                    escrow_id      TEXT PRIMARY KEY,
                    campaign_id    TEXT NOT NULL
                        REFERENCES earn_ad_campaigns(campaign_id),
                    advertiser_id  TEXT NOT NULL,
                    action         TEXT NOT NULL,
                    amount         TEXT NOT NULL,
                    balance_after  TEXT NOT NULL,
                    note           TEXT,
                    idempotency_key TEXT UNIQUE,
                    intent_id      TEXT,
                    wallet_tx_id       TEXT,
                    pool_receipt_id    TEXT,
                    pool_position_id   TEXT,
                    payload_hash       TEXT,
                    settlement_status  TEXT NOT NULL DEFAULT 'pending',
                    created_at     INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_escrow_campaign
                    ON earn_ad_escrow(campaign_id);

                CREATE TABLE IF NOT EXISTS earn_escrow_intents (
                    intent_id       TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    campaign_id     TEXT NOT NULL
                        REFERENCES earn_ad_campaigns(campaign_id),
                    action          TEXT NOT NULL,
                    amount          TEXT NOT NULL,
                    nonce           TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL,
                    wallet_address  TEXT,
                    requires_wallet_sig INTEGER NOT NULL DEFAULT 1,
                    expires_at      INTEGER NOT NULL,
                    consumed_at     INTEGER,
                    created_at      INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_escrow_intents_nonce
                    ON earn_escrow_intents(nonce);
                CREATE INDEX IF NOT EXISTS idx_earn_escrow_intents_idem
                    ON earn_escrow_intents(idempotency_key);

                CREATE TABLE IF NOT EXISTS earn_ad_events (
                    event_id      TEXT PRIMARY KEY,
                    campaign_id   TEXT NOT NULL,
                    creative_id   TEXT NOT NULL,
                    event_type    TEXT NOT NULL,
                    country       TEXT DEFAULT '',
                    earn_user_id  TEXT,
                    cost          TEXT NOT NULL DEFAULT '0.000000',
                    created_at    INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_events_campaign
                    ON earn_ad_events(campaign_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_earn_ad_events_type
                    ON earn_ad_events(event_type, created_at);

                CREATE TABLE IF NOT EXISTS earn_publishers (
                    publisher_id     TEXT PRIMARY KEY,
                    earn_user_id     TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    provider         TEXT NOT NULL,
                    provider_pub_id  TEXT,
                    label            TEXT NOT NULL DEFAULT '',
                    postback_url     TEXT,
                    postback_secret  TEXT,
                    status           TEXT NOT NULL DEFAULT 'pending_review',
                    reject_reason    TEXT,
                    approved_at      INTEGER,
                    created_at       INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_publishers_user
                    ON earn_publishers(earn_user_id);
                CREATE INDEX IF NOT EXISTS idx_earn_publishers_provider
                    ON earn_publishers(provider, provider_pub_id);

                CREATE TABLE IF NOT EXISTS earn_publisher_placements (
                    placement_id   TEXT PRIMARY KEY,
                    publisher_id   TEXT NOT NULL
                        REFERENCES earn_publishers(publisher_id),
                    placement_type TEXT NOT NULL DEFAULT 'survey',
                    site_url       TEXT,
                    status         TEXT NOT NULL DEFAULT 'active',
                    created_at     INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_publisher_placements_pub
                    ON earn_publisher_placements(publisher_id);

                CREATE TABLE IF NOT EXISTS earn_ad_delivery_proofs (
                    proof_id       TEXT PRIMARY KEY,
                    campaign_id    TEXT NOT NULL,
                    creative_id    TEXT NOT NULL,
                    placement      TEXT NOT NULL,
                    publisher_id   TEXT NOT NULL,
                    viewer_hash    TEXT NOT NULL,
                    country        TEXT,
                    signature      TEXT NOT NULL,
                    issued_at      INTEGER NOT NULL,
                    expires_at     INTEGER NOT NULL,
                    consumed_at    INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_delivery_proofs_expires
                    ON earn_ad_delivery_proofs(expires_at);
                CREATE INDEX IF NOT EXISTS idx_earn_ad_delivery_proofs_viewer
                    ON earn_ad_delivery_proofs(viewer_hash, campaign_id, issued_at);

                CREATE TABLE IF NOT EXISTS earn_ad_delivery_events (
                    event_id        TEXT PRIMARY KEY,
                    proof_id        TEXT NOT NULL,
                    campaign_id     TEXT NOT NULL,
                    creative_id     TEXT NOT NULL,
                    event_type      TEXT NOT NULL,
                    charged_amount  TEXT NOT NULL DEFAULT '0.000000',
                    viewer_hash     TEXT NOT NULL,
                    country         TEXT,
                    recorded_at     INTEGER NOT NULL,
                    UNIQUE(proof_id, event_type)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_delivery_events_campaign
                    ON earn_ad_delivery_events(campaign_id, recorded_at);

                CREATE TABLE IF NOT EXISTS earn_ad_pricing (
                    pricing_id     TEXT PRIMARY KEY,
                    campaign_type  TEXT NOT NULL UNIQUE,
                    min_bid        TEXT NOT NULL,
                    max_bid        TEXT NOT NULL,
                    default_bid    TEXT NOT NULL,
                    currency       TEXT NOT NULL DEFAULT 'THC',
                    updated_at     INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS earn_ad_treasury (
                    entry_id       TEXT PRIMARY KEY,
                    source_type    TEXT NOT NULL,
                    source_ref     TEXT NOT NULL,
                    campaign_id    TEXT,
                    amount         TEXT NOT NULL,
                    balance_after  TEXT NOT NULL,
                    note           TEXT,
                    created_at     INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_treasury_source
                    ON earn_ad_treasury(source_type, created_at);

                CREATE TABLE IF NOT EXISTS earn_ad_audit (
                    audit_id      TEXT PRIMARY KEY,
                    campaign_id   TEXT NOT NULL,
                    advertiser_id TEXT NOT NULL,
                    event_type    TEXT NOT NULL,
                    amount        TEXT,
                    event_ref     TEXT,
                    details       TEXT NOT NULL DEFAULT '{}',
                    created_at    INTEGER NOT NULL,
                    UNIQUE(event_type, event_ref)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_audit_campaign
                    ON earn_ad_audit(campaign_id, created_at);

                CREATE TABLE IF NOT EXISTS earn_advertiser_controls (
                    earn_user_id TEXT PRIMARY KEY
                        REFERENCES earn_accounts(earn_user_id),
                    status       TEXT NOT NULL DEFAULT 'active',
                    reason       TEXT,
                    updated_at   INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS earn_ad_vip_credits (
                    credit_id      TEXT PRIMARY KEY,
                    earn_user_id   TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    campaign_id    TEXT NOT NULL,
                    milestone_thc  TEXT NOT NULL,
                    credit_amount  TEXT NOT NULL,
                    credited_at    INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_ad_vip_credits_user
                    ON earn_ad_vip_credits(earn_user_id, campaign_id);

                CREATE TABLE IF NOT EXISTS earn_walletless_intents (
                    intent_id       TEXT PRIMARY KEY,
                    earn_user_id    TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    campaign_id     TEXT NOT NULL
                        REFERENCES earn_ad_campaigns(campaign_id),
                    action          TEXT NOT NULL,
                    amount          TEXT NOT NULL,
                    nonce           TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL,
                    csrf_token      TEXT NOT NULL,
                    expires_at      INTEGER NOT NULL,
                    consumed_at     INTEGER,
                    created_at      INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_earn_walletless_intents_nonce
                    ON earn_walletless_intents(nonce);

                CREATE TABLE IF NOT EXISTS earn_activity_checkins (
                    checkin_id     TEXT PRIMARY KEY,
                    earn_user_id   TEXT NOT NULL
                        REFERENCES earn_accounts(earn_user_id),
                    checkin_type   TEXT NOT NULL DEFAULT 'manual',
                    utc_date       TEXT NOT NULL,
                    created_at     INTEGER NOT NULL,
                    UNIQUE(earn_user_id, utc_date)
                );
                CREATE INDEX IF NOT EXISTS idx_earn_activity_checkins_user
                    ON earn_activity_checkins(earn_user_id, utc_date);

                CREATE TABLE IF NOT EXISTS earn_dormancy_status (
                    earn_user_id   TEXT PRIMARY KEY
                        REFERENCES earn_accounts(earn_user_id),
                    is_dormant     INTEGER NOT NULL DEFAULT 0,
                    dormant_since  INTEGER,
                    last_activity  INTEGER,
                    reactivation_streak INTEGER NOT NULL DEFAULT 0,
                    reactivated_at INTEGER,
                    policy_version TEXT NOT NULL DEFAULT 'dormancy-v1',
                    updated_at     INTEGER NOT NULL
                );
            """)
            account_columns = {
                row[1] for row in con.execute("PRAGMA table_info(earn_accounts)")
            }
            if "account_kind" not in account_columns:
                con.execute(
                    "ALTER TABLE earn_accounts ADD COLUMN account_kind TEXT NOT NULL DEFAULT 'human'"
                )
            # Existing production Earn databases predate the provider
            # clearance and separate internal hold fields. SQLite lacks ADD COLUMN IF NOT
            # EXISTS, so use a narrow, fixed migration list rather than any
            # dynamic SQL based on external input.
            existing = {
                row[1] for row in con.execute("PRAGMA table_info(thc_ledger)")
            }
            for column, definition in (
                ("provider_status", "TEXT"),
                ("received_at", "INTEGER"),
                ("estimated_clearance_at", "INTEGER"),
                ("cleared_at", "INTEGER"),
                ("reversal_reason", "TEXT"),
                ("earn_hold_started_at", "INTEGER"),
                ("earn_hold_until", "INTEGER"),
                ("earn_hold_released_at", "INTEGER"),
                ("earn_hold_policy", "TEXT"),
            ):
                if column not in existing:
                    con.execute(f"ALTER TABLE thc_ledger ADD COLUMN {column} {definition}")
            con.commit()
            con.execute("BEGIN IMMEDIATE")
            # Apply the newly authorized internal policy only to verified,
            # still-pending receipts; never relock an existing available balance.
            rows = con.execute(
                f"""SELECT l.entry_id, COALESCE(l.received_at, l.created_at) AS first_received
                    FROM thc_ledger l WHERE l.state='pending' AND l.earn_hold_until IS NULL
                    AND {_VERIFIED_PROVIDER_RECEIPT_SQL}""",
            ).fetchall()
            for row in rows:
                self._attach_earn_hold_in_tx(con, row["entry_id"], row["first_received"])
            con.commit()
            # Migration: add wallet_tx_id to staking positions for existing DBs
            pos_cols = {
                row[1] for row in con.execute("PRAGMA table_info(earn_staking_positions)")
            }
            if "wallet_tx_id" not in pos_cols:
                con.execute("ALTER TABLE earn_staking_positions ADD COLUMN wallet_tx_id TEXT")
                con.commit()
            if "idempotency_key" not in pos_cols:
                con.execute("ALTER TABLE earn_staking_positions ADD COLUMN idempotency_key TEXT")
                con.commit()
            if "fee_policy_version" not in pos_cols:
                con.execute("ALTER TABLE earn_staking_positions ADD COLUMN fee_policy_version TEXT NOT NULL DEFAULT 'legacy_fee_free'")
                con.commit()
            if "term" not in pos_cols:
                con.execute("ALTER TABLE earn_staking_positions ADD COLUMN term TEXT NOT NULL DEFAULT 'flex'")
                con.commit()
            if "unlock_at" not in pos_cols:
                con.execute("ALTER TABLE earn_staking_positions ADD COLUMN unlock_at INTEGER")
                con.commit()
            campaign_cols = {
                row[1] for row in con.execute("PRAGMA table_info(earn_ad_campaigns)")
            }
            for column, definition in (
                ("policy_status", "TEXT NOT NULL DEFAULT 'pending'"),
                ("policy_reason", "TEXT"),
                ("policy_checked_at", "INTEGER"),
            ):
                if column not in campaign_cols:
                    con.execute(
                        f"ALTER TABLE earn_ad_campaigns ADD COLUMN {column} {definition}"
                    )
            creative_cols = {
                row[1] for row in con.execute("PRAGMA table_info(earn_ad_creatives)")
            }
            if "policy_checked_at" not in creative_cols:
                con.execute(
                    "ALTER TABLE earn_ad_creatives ADD COLUMN policy_checked_at INTEGER"
                )
            con.commit()
            now = int(time.time())
            for ctype, vals in _AD_PRICING_DEFAULTS.items():
                existing = con.execute(
                    "SELECT 1 FROM earn_ad_pricing WHERE campaign_type = ?",
                    (ctype,),
                ).fetchone()
                if not existing:
                    con.execute(
                        """INSERT INTO earn_ad_pricing
                           (pricing_id, campaign_type, min_bid, max_bid,
                            default_bid, currency, updated_at)
                           VALUES (?,?,?,?,?,'THC',?)""",
                        (f"price_{ctype}", ctype, vals["min_bid"],
                         vals["max_bid"], vals["default_bid"], now),
                    )
            con.commit()
        finally:
            con.close()

    # ── CPX identity (server-side only) ──────────────────────────────────

    def _cpx_id(self, earn_user_id: str) -> str:
        digest = hmac.new(
            self._identity_key, earn_user_id.encode(), hashlib.sha256,
        ).hexdigest()
        return "thr_" + digest[:40]

    def provider_user_id(self, earn_user_id: str, provider: str) -> str:
        """Return a stable opaque provider identity (max 32 chars).

        Provider walls must never receive an email, wallet address, or the
        account primary key.  The mapping is written before a provider URL is
        issued, so an incoming postback can only resolve a user who actually
        opened that provider through Earn.
        """
        provider = (provider or "").strip().lower()
        if provider not in ("bitcotasks", "pure", "timewall"):
            raise EarnError("unsupported_earn_provider")
        with self._tx() as con:
            existing = con.execute(
                """SELECT provider_user_id FROM earn_provider_identities
                   WHERE provider = ? AND earn_user_id = ?""",
                (provider, earn_user_id),
            ).fetchone()
            if existing:
                return str(existing["provider_user_id"])
            user = con.execute(
                "SELECT 1 FROM earn_accounts WHERE earn_user_id = ?",
                (earn_user_id,),
            ).fetchone()
            if not user:
                raise EarnError("unknown_earn_user")
            digest = hmac.new(
                self._identity_key,
                f"{provider}:{earn_user_id}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            prefix = {"bitcotasks": "bt_", "pure": "ps_", "timewall": "tw_"}[provider]
            provider_user_id = prefix + digest[:28]
            con.execute(
                """INSERT INTO earn_provider_identities
                   (provider, provider_user_id, earn_user_id, created_at)
                   VALUES (?,?,?,?)""",
                (provider, provider_user_id, earn_user_id, int(time.time())),
            )
            return provider_user_id

    # ── Registration ─────────────────────────────────────────────────────

    def register(
        self, email: str, password: str, ref_code: str | None = None,
    ) -> dict[str, Any]:
        email = _validate_email(email)
        password = _validate_password(password)
        uid = "earn_" + secrets.token_urlsafe(18)
        cpx_id = self._cpx_id(uid)
        now = int(time.time())
        pw_hash = _hash_password(password)
        with self._tx() as con:
            existing = con.execute(
                "SELECT 1 FROM earn_accounts WHERE email = ?", (email,),
            ).fetchone()
            if existing:
                raise EarnError("email_already_registered")
            con.execute(
                """INSERT INTO earn_accounts
                   (earn_user_id, email, password_hash, email_verified,
                    cpx_ext_user_id, created_at, updated_at)
                   VALUES (?,?,?,0,?,?,?)""",
                (uid, email, pw_hash, cpx_id, now, now),
            )
            if ref_code:
                referrer = con.execute(
                    "SELECT earn_user_id FROM earn_accounts WHERE earn_user_id = ?",
                    (ref_code,),
                ).fetchone()
                if referrer:
                    con.execute(
                        """INSERT OR IGNORE INTO earn_referrals
                           (referrer_id, referred_id, ref_code, created_at)
                           VALUES (?,?,?,?)""",
                        (ref_code, uid, ref_code, now),
                    )
        return {"earn_user_id": uid, "email": email, "email_verified": False}

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        """Return the public account identity for an exact normalized email."""
        email = _validate_email(email)
        with self._tx() as con:
            row = con.execute(
                """SELECT earn_user_id, email, email_verified, cpx_ext_user_id
                   FROM earn_accounts WHERE email = ?""",
                (email,),
            ).fetchone()
            return dict(row) if row else None

    # ── Rate limiting ────────────────────────────────────────────────────

    def _check_rate_limit(self, con: sqlite3.Connection, email: str) -> None:
        key = hashlib.sha256(email.lower().encode()).hexdigest()
        now = int(time.time())
        row = con.execute(
            "SELECT * FROM earn_login_attempts WHERE attempt_key = ?", (key,),
        ).fetchone()
        if row and row["locked_until"] > now:
            raise EarnError("account_temporarily_locked")
        if row and now - row["window_start"] > _RATE_WINDOW:
            con.execute(
                "DELETE FROM earn_login_attempts WHERE attempt_key = ?", (key,),
            )
            row = None
        if row and row["attempts"] >= _RATE_MAX_ATTEMPTS:
            con.execute(
                "UPDATE earn_login_attempts SET locked_until = ? WHERE attempt_key = ?",
                (now + _RATE_LOCKOUT, key),
            )
            raise EarnError("account_temporarily_locked")
        if not row:
            con.execute(
                "INSERT INTO earn_login_attempts VALUES (?, 0, ?, 0)",
                (key, now),
            )

    def _record_failed_attempt(self, con: sqlite3.Connection, email: str) -> None:
        key = hashlib.sha256(email.lower().encode()).hexdigest()
        now = int(time.time())
        con.execute(
            "UPDATE earn_login_attempts SET attempts = attempts + 1 WHERE attempt_key = ?",
            (key,),
        )
        row = con.execute(
            "SELECT attempts FROM earn_login_attempts WHERE attempt_key = ?",
            (key,),
        ).fetchone()
        if row and row["attempts"] >= _RATE_MAX_ATTEMPTS:
            con.execute(
                "UPDATE earn_login_attempts SET locked_until = ? WHERE attempt_key = ?",
                (now + _RATE_LOCKOUT, key),
            )

    def _clear_rate_limit(self, con: sqlite3.Connection, email: str) -> None:
        key = hashlib.sha256(email.lower().encode()).hexdigest()
        con.execute(
            "DELETE FROM earn_login_attempts WHERE attempt_key = ?", (key,),
        )

    # ── Login ────────────────────────────────────────────────────────────

    def login(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        email = _validate_email(email)
        if not password:
            raise EarnError("invalid_credentials")

        # TX 1: rate-limit gate (commits whether it passes or raises)
        with self._tx() as con:
            self._check_rate_limit(con, email)

        # TX 2: credential check + record outcome (commits before raise)
        failed = False
        account_row = None
        with self._tx() as con:
            row = con.execute(
                "SELECT * FROM earn_accounts WHERE email = ?", (email,),
            ).fetchone()
            if not row or not _verify_password(password, row["password_hash"]):
                self._record_failed_attempt(con, email)
                failed = True
            else:
                account_row = dict(row)

        if failed:
            raise EarnError("invalid_credentials")

        # TX 3: success — clear rate limit, create session
        with self._tx() as con:
            self._clear_rate_limit(con, email)
            token = secrets.token_urlsafe(32)
            now = int(time.time())
            con.execute(
                "INSERT INTO earn_sessions VALUES (?,?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    account_row["earn_user_id"],
                    now + _SESSION_TTL,
                    now,
                ),
            )

        return {
            "earn_user_id": account_row["earn_user_id"],
            "email": account_row["email"],
            "email_verified": bool(account_row["email_verified"]),
        }, token

    # ── Session ──────────────────────────────────────────────────────────

    def user_for_session(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        with self._tx() as con:
            row = con.execute(
                """SELECT a.earn_user_id, a.email, a.email_verified,
                          a.cpx_ext_user_id
                   FROM earn_sessions s
                   JOIN earn_accounts a ON a.earn_user_id = s.earn_user_id
                   WHERE s.token_hash = ? AND s.expires_at >= ?""",
                (key, int(time.time())),
            ).fetchone()
            return dict(row) if row else None

    def logout(self, token: str) -> bool:
        if not token:
            return False
        key = hashlib.sha256(token.encode()).hexdigest()
        with self._tx() as con:
            cur = con.execute(
                "DELETE FROM earn_sessions WHERE token_hash = ?", (key,),
            )
            return cur.rowcount > 0

    def rotate_session(self, old_token: str) -> tuple[str, int] | None:
        if not old_token:
            return None
        old_key = hashlib.sha256(old_token.encode()).hexdigest()
        with self._tx() as con:
            row = con.execute(
                "SELECT earn_user_id FROM earn_sessions WHERE token_hash = ? AND expires_at >= ?",
                (old_key, int(time.time())),
            ).fetchone()
            if not row:
                return None
            con.execute(
                "DELETE FROM earn_sessions WHERE token_hash = ?", (old_key,),
            )
            new_token = secrets.token_urlsafe(32)
            now = int(time.time())
            expires = now + _SESSION_TTL
            con.execute(
                "INSERT INTO earn_sessions VALUES (?,?,?,?)",
                (
                    hashlib.sha256(new_token.encode()).hexdigest(),
                    row["earn_user_id"],
                    expires,
                    now,
                ),
            )
            return new_token, expires

    # ── Wallet proof / account linking ───────────────────────────────────

    @staticmethod
    def _wallet_address(wallet_address: str) -> str:
        wallet_address = (wallet_address or "").strip().upper()
        if not re.fullmatch(r"THR…60986 tokens truncated…:
        response.set_cookie(
            _SESSION_COOKIE,
            token,
            max_age=_SESSION_TTL,
            secure=True,
            httponly=True,
            samesite="Lax",
            path="/",
        )
        return response

    def _earn_admin_authorized() -> tuple[bool, int, str]:
        """Gate operational publisher moderation behind an explicit secret.

        Publisher account sessions prove ownership of a publisher profile;
        they never confer the right to approve other publishers.  Keep this
        separate from browser authentication and fail closed if an operator
        has not configured the moderation credential.
        """
        expected = os.getenv("EARN_ADMIN_TOKEN", "").strip()
        if not expected:
            return False, 503, "earn_admin_not_configured"
        received = request.headers.get("X-Earn-Admin-Token", "")
        if not hmac.compare_digest(expected, received):
            return False, 403, "earn_admin_required"
        return True, 200, ""

    @app.post("/api/earn/register")
    def earn_register():
        data = request.get_json(silent=True) or {}
        ref_code = str(data.get("ref", "")).strip() or None
        try:
            user = store.register(
                str(data.get("email", "")),
                str(data.get("password", "")),
                ref_code=ref_code,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **user), 201

    @app.post("/api/earn/login")
    def earn_login():
        data = request.get_json(silent=True) or {}
        try:
            user, token = store.login(
                str(data.get("email", "")),
                str(data.get("password", "")),
            )
        except EarnError as exc:
            code = 429 if "locked" in str(exc) else 401
            return jsonify(ok=False, error=str(exc)), code
        response = jsonify(
            ok=True,
            earn_user_id=user["earn_user_id"],
            email=user["email"],
            access_token=token,
            expires_in=_SESSION_TTL,
        )
        return _set_session_cookie(response, token)

    @app.post("/api/earn/logout")
    def earn_logout():
        user, token = _current_user()
        if user and token:
            store.logout(token)
        response = jsonify(ok=True)
        response.delete_cookie(_SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="Lax")
        return response

    @app.get("/api/earn/me")
    def earn_me():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        link = store.wallet_link_for_user(user["earn_user_id"])
        return jsonify(
            ok=True,
            earn_user_id=user["earn_user_id"],
            email=user["email"],
            email_verified=bool(user["email_verified"]),
            wallet_address=link["wallet_address"] if link else None,
            loyalty=store.loyalty_status(user["earn_user_id"]),
        )

    @app.get("/api/earn/wallet-unlock/status")
    def earn_wallet_unlock_status():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        pledges = store.wallet_unlock_pledges(user["earn_user_id"])
        return jsonify(
            ok=True,
            enabled=_wallet_unlock_enabled(),
            sponsored_enabled=any(
                pledge["pledge_kind"] == "sponsored" and pledge["status"] == "reserved"
                for pledge in pledges
            ),
            pledge_thc=str(EarnAccountStore._WALLET_UNLOCK_THC),
            pledges=pledges,
        )

    @app.post("/api/earn/wallet-unlock/pledge")
    def earn_wallet_unlock_pledge():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        if not _wallet_unlock_enabled():
            return jsonify(ok=False, error="earn_wallet_unlock_not_enabled"), 409
        data = request.get_json(silent=True) or {}
        try:
            pledge = store.create_wallet_unlock_pledge(
                user["earn_user_id"],
                idempotency_key=str(data.get("idempotency_key", "")),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **pledge), 201

    @app.post("/api/earn/wallet-unlock/cancel")
    def earn_wallet_unlock_cancel():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        if not _wallet_unlock_enabled():
            return jsonify(ok=False, error="earn_wallet_unlock_not_enabled"), 409
        data = request.get_json(silent=True) or {}
        try:
            pledge = store.release_wallet_unlock_pledge(
                user["earn_user_id"], str(data.get("pledge_id", "")),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **pledge)

    @app.post("/api/earn/service-account/pythia/challenge")
    def earn_pythia_service_account_challenge():
        try:
            challenge = store.pythia_service_account_challenge()
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 503
        response = jsonify(ok=True, **challenge)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/earn/service-account/pythia/complete")
    def earn_pythia_service_account_complete():
        data = request.get_json(silent=True) or {}
        challenge_id = str(data.get("challenge_id", ""))
        public_key = str(data.get("public_key", ""))
        signature = str(data.get("signature", ""))
        mobile_approval_id = str(data.get("mobile_approval_id", ""))
        try:
            wallet_address = store.pythia_system_wallet_address()
            challenge = store.wallet_challenge_for_proof(
                challenge_id=challenge_id,
                purpose="service_enroll",
                wallet_address=wallet_address,
            )
            if not verify_earn_wallet_proof(
                challenge, wallet_address=wallet_address,
                public_key=public_key, signature=signature,
            ):
                return jsonify(ok=False, error="invalid_wallet_proof"), 403
            if _wallet_link_requires_mobile_approval(wallet_address) and not _verified_mobile_wallet_approval(
                mobile_approval_id, wallet_address,
            ):
                return jsonify(ok=False, error="mobile_wallet_approval_required"), 403
            service_account = store.provision_pythia_service_account(
                challenge_id=challenge_id, public_key=public_key, signature=signature,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        response = jsonify(ok=True, **service_account)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/admin/earn/service-account/pythia/provision")
    def earn_pythia_service_account_provision():
        # Operator-only enrollment: the key stays encrypted at rest and is
        # used only in process to sign this one-time challenge.
        from server import PYTHIA_V1_WALLET_FILE, require_admin

        denied = require_admin()
        if denied:
            return denied

        if not os.getenv("EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS", "").strip():
            return jsonify(
                ok=False,
                error="pythia_service_wallet_address_not_configured",
            ), 503
        try:
            wallet_address = store.pythia_system_wallet_address()
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 503

        data = request.get_json(silent=True) or {}
        mobile_approval_id = str(data.get("mobile_approval_id", "")).strip()
        if _wallet_link_requires_mobile_approval(wallet_address) and not _verified_mobile_wallet_approval(
            mobile_approval_id, wallet_address,
        ):
            return jsonify(ok=False, error="mobile_wallet_approval_required"), 403

        try:
            from services.pythia_earn_signer import (
                PythiaEarnSignerError,
                sign_service_account_challenge,
            )
        except ImportError:
            return jsonify(ok=False, error="pythia_signer_unavailable"), 503

        try:
            challenge = store.pythia_service_account_challenge()
            public_key, signature = sign_service_account_challenge(
                wallet_path=PYTHIA_V1_WALLET_FILE,
                expected_wallet_address=wallet_address,
                challenge=challenge,
                key_secret=os.getenv("PYTHIA_EVM_KEY_SECRET", ""),
            )
            service_account = store.provision_pythia_service_account(
                challenge_id=challenge["challenge_id"],
                public_key=public_key,
                signature=signature,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        except PythiaEarnSignerError as exc:
            return jsonify(ok=False, error=str(exc)), 503

        response = jsonify(ok=True, **service_account)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/earn/wallet-link/challenge")
    def earn_wallet_link_challenge():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        try:
            challenge = store.wallet_link_challenge(
                user["earn_user_id"], str(data.get("wallet_address", "")),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **challenge)

    @app.post("/api/earn/wallet-link/complete")
    def earn_wallet_link_complete():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        challenge_id = str(data.get("challenge_id", ""))
        wallet_address = str(data.get("wallet_address", ""))
        pledge_id = str(data.get("wallet_unlock_pledge_id", "")).strip() or None
        if pledge_id and not _wallet_unlock_enabled():
            sponsored = [
                pledge for pledge in store.wallet_unlock_pledges(user["earn_user_id"])
                if pledge["pledge_id"] == pledge_id
                and pledge["pledge_kind"] == "sponsored"
                and pledge["status"] == "reserved"
            ]
            if len(sponsored) != 1:
                return jsonify(ok=False, error="earn_wallet_unlock_not_enabled"), 409
        try:
            challenge = store.wallet_challenge_for_proof(
                challenge_id=challenge_id, purpose="link", wallet_address=wallet_address,
                earn_user_id=user["earn_user_id"],
            )
            if not verify_earn_wallet_proof(
                challenge, wallet_address=wallet_address,
                public_key=str(data.get("public_key", "")),
                signature=str(data.get("signature", "")),
            ):
                return jsonify(ok=False, error="invalid_wallet_proof"), 403
            # A registered mobile 3FA device is an extra confirmation channel
            # for desktop/QR pairing.  It supplements, but never replaces,
            # the signed, single-use Earn challenge verified above.
            if _wallet_link_requires_mobile_approval(wallet_address) and not _verified_mobile_wallet_approval(
                str(data.get("mobile_approval_id", "")), wallet_address,
            ):
                return jsonify(ok=False, error="mobile_wallet_approval_required"), 403
            link = store.complete_wallet_link(
                challenge_id=challenge_id, earn_user_id=user["earn_user_id"],
                wallet_address=wallet_address, public_key=str(data.get("public_key", "")),
                wallet_unlock_pledge_id=pledge_id,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **link)

    @app.post("/api/earn/wallet-session/challenge")
    def earn_wallet_session_challenge():
        data = request.get_json(silent=True) or {}
        try:
            challenge = store.wallet_login_challenge(str(data.get("wallet_address", "")))
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **challenge)

    @app.post("/api/earn/wallet-session/complete")
    def earn_wallet_session_complete():
        data = request.get_json(silent=True) or {}
        challenge_id = str(data.get("challenge_id", ""))
        wallet_address = str(data.get("wallet_address", ""))
        try:
            challenge = store.wallet_challenge_for_proof(
                challenge_id=challenge_id, purpose="login", wallet_address=wallet_address,
            )
            if not verify_earn_wallet_proof(
                challenge, wallet_address=wallet_address,
                public_key=str(data.get("public_key", "")),
                signature=str(data.get("signature", "")),
            ):
                return jsonify(ok=False, error="invalid_wallet_proof"), 403
            user, token = store.complete_wallet_login(
                challenge_id=challenge_id, wallet_address=wallet_address,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 401
        # The wallet-proof flow needs no JavaScript-visible bearer token.
        # Keep the session confined to the Secure, HttpOnly cookie.
        response = jsonify(ok=True, earn_user_id=user["earn_user_id"], email=user["email"])
        return _set_session_cookie(response, token)

    @app.get("/api/earn/balance")
    def earn_balance():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        balance = store.thc_balance(user["earn_user_id"])
        return jsonify(ok=True, currency="THC", **balance)

    @app.get("/api/earn/history")
    def earn_history():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        entries = store.thc_history(user["earn_user_id"])
        return jsonify(ok=True, entries=entries)

    @app.get("/api/earn/goblins-wood/progress")
    def earn_goblins_wood_progress():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        response = jsonify(ok=True, **store.goblins_wood_progress(user["earn_user_id"]))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/earn/history/<entry_id>")
    def earn_receipt_details(entry_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            details = store.thc_receipt_details(user["earn_user_id"], entry_id)
        except EarnError:
            return jsonify(ok=False, error="receipt_not_found"), 404
        response = jsonify(ok=True, server_now=int(time.time()), **details)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/earn/leaderboard")
    def earn_leaderboard():
        user, _ = _current_user()
        period = request.args.get("period", "monthly")
        data = store.leaderboard(
            caller_user_id=user["earn_user_id"] if user else None,
            period=period,
        )
        response = jsonify(ok=True, **data)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/earn/staking/pools")
    def earn_staking_pools():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        pools = store.staking_pools()
        return jsonify(ok=True, pools=pools)

    @app.get("/api/earn/staking/positions")
    def earn_staking_positions():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        positions = store.staking_positions(user["earn_user_id"])
        return jsonify(ok=True, positions=positions)

    @app.get("/api/earn/staking/fee-quote")
    def earn_staking_fee_quote():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            quote = store.staking_fee_quote(
                str(request.args.get("pool_id", "")), str(request.args.get("amount", "")),
                term=str(request.args.get("term", "flex")),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        response = jsonify(ok=True, **quote)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/earn/staking/stake")
    def earn_staking_stake():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        # Earn session authentication does not prove wallet authorization for a
        # specific THR debit. Pause new THR stakes until a signed, expiring
        # wallet intent is verified by the server. Existing unstake remains open.
        requested_pool = str(data.get("pool_id", ""))
        if any(p["pool_id"] == requested_pool and p["token"] == "THR"
               for p in store.staking_pools()):
            return jsonify(ok=False, error="thr_stake_requires_signed_wallet_intent"), 409
        try:
            position = store.create_stake(
                user["earn_user_id"],
                str(data.get("pool_id", "")),
                str(data.get("amount", "")),
                idempotency_key=str(data.get("idempotency_key", "")),
                accepted_fee=data.get("accepted_fee"),
                term=str(data.get("term", "flex")),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **position)

    @app.post("/api/earn/staking/unstake")
    def earn_staking_unstake():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        try:
            result = store.request_unstake(
                user["earn_user_id"],
                str(data.get("position_id", "")),
                accepted_fee=data.get("accepted_fee"),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/pools/public")
    def earn_pools_public():
        pools = store.staking_pools()
        public_pools = []
        for p in pools:
            public_pools.append({
                "pool_id": p["pool_id"],
                "token": p["token"],
                "label": p["label"],
                "base_apy": p["base_apy"],
                "boosted_apy": p["boosted_apy"],
                "min_stake": p["min_stake"],
                "total_staked": p["total_staked"],
                "stakers": p["stakers"],
            })
        return jsonify(ok=True, pools=public_pools, last_updated=int(time.time()))

    @app.get("/api/earn/ads")
    def earn_ads():
        placement = request.args.get("placement", "earn")
        if placement not in ("earn", "basketball", "general"):
            return jsonify(ok=False, error="invalid_placement"), 400
        ads = store.list_ads(placement)
        return jsonify(ok=True, ads=ads)

    @app.post("/api/earn/ads/impression")
    def earn_ad_impression():
        data = request.get_json(silent=True) or {}
        ad_id = str(data.get("ad_id", "")).strip()
        if ad_id:
            store.record_ad_impression(ad_id)
        return jsonify(ok=True)

    @app.post("/api/earn/ads/click")
    def earn_ad_click():
        data = request.get_json(silent=True) or {}
        ad_id = str(data.get("ad_id", "")).strip()
        if ad_id:
            store.record_ad_click(ad_id)
        return jsonify(ok=True)

    @app.post("/api/earn/ads/create")
    def earn_ad_create():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        data = request.get_json(silent=True) or {}
        title = str(data.get("title", "")).strip()
        image_url = str(data.get("image_url", "")).strip()
        target_url = str(data.get("target_url", "")).strip()
        if not title or not image_url or not target_url:
            return jsonify(ok=False, error="missing_fields"), 400
        placement = str(data.get("placement", "earn")).strip()
        priority = int(data.get("priority", 0))
        expires_at = data.get("expires_at")
        result = store.create_ad(
            title=title,
            image_url=image_url,
            target_url=target_url,
            placement=placement,
            priority=priority,
            expires_at=int(expires_at) if expires_at else None,
        )
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/delete")
    def earn_ad_delete():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        data = request.get_json(silent=True) or {}
        ad_id = str(data.get("ad_id", "")).strip()
        if not ad_id:
            return jsonify(ok=False, error="missing_ad_id"), 400
        deleted = store.delete_ad(ad_id)
        return jsonify(ok=True, deleted=deleted)

    # ── Ad Marketplace API Routes ─────────────────────────────────────

    @app.post("/api/earn/ads/campaign/create")
    def earn_campaign_create():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        if not name:
            return jsonify(ok=False, error="missing_name"), 400
        try:
            result = store.create_campaign(
                advertiser_id=user["earn_user_id"],
                name=name,
                campaign_type=str(data.get("campaign_type", "cpm")).strip(),
                bid_amount=str(data.get("bid_amount", "1.000000")).strip(),
                daily_budget=str(data.get("daily_budget", "0")).strip(),
                total_budget=str(data.get("total_budget", "0")).strip(),
                country_targets=str(data.get("country_targets", "")).strip(),
                placement=str(data.get("placement", "earn")).strip(),
                starts_at=int(data["starts_at"]) if data.get("starts_at") else None,
                ends_at=int(data["ends_at"]) if data.get("ends_at") else None,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/ads/campaign/list")
    def earn_campaign_list():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        campaigns = store.list_advertiser_campaigns(user["earn_user_id"])
        return jsonify(ok=True, campaigns=campaigns)

    @app.get("/api/earn/ads/campaign/<campaign_id>")
    def earn_campaign_get(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        camp = store.get_campaign(campaign_id)
        if not camp or camp["advertiser_id"] != user["earn_user_id"]:
            return jsonify(ok=False, error="campaign_not_found"), 404
        return jsonify(ok=True, campaign=camp)

    @app.get("/api/earn/ads/campaign/<campaign_id>/funding-quote")
    def earn_campaign_funding_quote(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            quote = store.campaign_funding_quote(
                campaign_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 404
        return jsonify(ok=True, **quote)

    @app.post("/api/earn/ads/campaign/<campaign_id>/update")
    def earn_campaign_update(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        try:
            result = store.update_campaign(
                campaign_id, user["earn_user_id"], **data,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/pause")
    def earn_campaign_pause(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.pause_campaign(campaign_id, user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/resume")
    def earn_campaign_resume(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.resume_campaign(campaign_id, user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/cancel")
    def earn_campaign_cancel(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.cancel_campaign(campaign_id, user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/creative/add")
    def earn_creative_add(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        title = str(data.get("title", "")).strip()
        image_url = str(data.get("image_url", "")).strip()
        target_url = str(data.get("target_url", "")).strip()
        if not title or not image_url or not target_url:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.add_creative(
                campaign_id, user["earn_user_id"],
                title, image_url, target_url,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/ads/campaign/<campaign_id>/creative/list")
    def earn_creative_list(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            creatives = store.list_creatives(
                campaign_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, creatives=creatives)

    @app.post("/api/earn/ads/moderate/campaign")
    def earn_moderate_campaign():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        data = request.get_json(silent=True) or {}
        campaign_id = str(data.get("campaign_id", "")).strip()
        action = str(data.get("action", "")).strip()
        reason = str(data.get("reason", "")).strip()
        if not campaign_id or not action:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.moderate_campaign(campaign_id, action, reason)
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/moderate/creative")
    def earn_moderate_creative():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        data = request.get_json(silent=True) or {}
        creative_id = str(data.get("creative_id", "")).strip()
        action = str(data.get("action", "")).strip()
        reason = str(data.get("reason", "")).strip()
        if not creative_id or not action:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.moderate_creative(creative_id, action, reason)
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/escrow/intent")
    def earn_escrow_intent():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        campaign_id = str(data.get("campaign_id", "")).strip()
        action = str(data.get("action", "")).strip()
        amount = str(data.get("amount", "")).strip()
        if not campaign_id or not action or not amount:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.escrow_create_intent(
                user["earn_user_id"], campaign_id, action, amount,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/escrow/execute")
    def earn_escrow_execute():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        intent_id = str(data.get("intent_id", "")).strip()
        nonce = str(data.get("nonce", "")).strip()
        wallet_signature = str(
            data.get("wallet_signature", ""),
        ).strip() or None
        if not intent_id or not nonce:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.escrow_execute(
                intent_id, user["earn_user_id"],
                nonce, wallet_signature,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/ads/escrow/balance/<campaign_id>")
    def earn_escrow_balance(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        camp = store.get_campaign(campaign_id)
        if not camp or camp["advertiser_id"] != user["earn_user_id"]:
            return jsonify(ok=False, error="campaign_not_found"), 404
        balance = store.escrow_balance(campaign_id)
        return jsonify(ok=True, balance=balance)

    @app.get("/api/earn/ads/pricing")
    def earn_ad_pricing():
        pricing = store.get_ad_pricing()
        return jsonify(ok=True, pricing=pricing)

    @app.post("/api/earn/ads/escrow/walletless/intent")
    def earn_walletless_escrow_intent():
        user, raw_token = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest() if raw_token else ""
        data = request.get_json(silent=True) or {}
        campaign_id = str(data.get("campaign_id", "")).strip()
        action = str(data.get("action", "")).strip()
        amount = str(data.get("amount", "")).strip()
        if not campaign_id or not action or not amount:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.escrow_create_intent_walletless(
                user["earn_user_id"], campaign_id, action, amount,
                session_token_hash=token_hash,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/escrow/walletless/execute")
    def earn_walletless_escrow_execute():
        user, raw_token = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest() if raw_token else ""
        data = request.get_json(silent=True) or {}
        intent_id = str(data.get("intent_id", "")).strip()
        nonce = str(data.get("nonce", "")).strip()
        csrf_token = str(data.get("csrf_token", "")).strip()
        if not intent_id or not nonce or not csrf_token:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.escrow_execute_walletless(
                intent_id, user["earn_user_id"], nonce,
                csrf_token, session_token_hash=token_hash,
            )
        except (EarnError, InvalidOperation, ValueError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/activate")
    def earn_campaign_activate(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.activate_campaign(
                campaign_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/ads/campaign/<campaign_id>/refund")
    def earn_campaign_refund(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.process_campaign_refund(
                campaign_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/ads/treasury/summary")
    def earn_treasury_summary():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        summary = store.treasury_summary()
        return jsonify(ok=True, **summary)

    @app.get("/api/earn/ads/report/aggregate")
    def earn_ads_aggregate_report():
        mgmt_token = request.headers.get("X-Admin-Key", "").strip()
        if not mgmt_token or mgmt_token != os.getenv("EARN_MGMT_TOKEN", "").strip():
            return jsonify(ok=False, error="unauthorized"), 403
        return jsonify(ok=True, rows=store.ad_aggregate_report())

    @app.get("/api/earn/ads/serve")
    def earn_ads_serve():
        if not os.getenv("EARN_DELIVERY_SECRET", ""):
            return jsonify(ok=False, error="verified_ad_delivery_required"), 503

        placement = request.args.get("placement", "")
        publisher_id = request.args.get("publisher_id", "")
        viewer_hash = request.args.get("viewer_hash", "")
        country = request.args.get("country") or None

        if not placement or not publisher_id or not viewer_hash:
            return jsonify(ok=False, error="missing_params"), 400

        try:
            result = store.verified_serve(
                placement=placement,
                publisher_id=publisher_id,
                viewer_hash=viewer_hash,
                country=country,
                publisher_secret=request.headers.get("X-Publisher-Key", ""),
            )
            return jsonify(ok=True, **result)
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400

    @app.get("/api/earn/ads/publisher/preflight")
    def earn_ads_publisher_preflight():
        result = store.publisher_delivery_preflight(
            request.args.get("publisher_id", ""),
            request.headers.get("X-Publisher-Key", ""),
        )
        return jsonify(**result)

    @app.post("/api/earn/ads/serve/event")
    def earn_ads_serve_event():
        if not os.getenv("EARN_DELIVERY_SECRET", ""):
            return jsonify(ok=False, error="verified_ad_event_required"), 503

        body = request.get_json(silent=True) or {}
        proof_id = body.get("proof_id", "")
        event_type = body.get("event_type", "")
        proof_token = body.get("proof_token", "")

        if not proof_id or not event_type or not proof_token:
            return jsonify(ok=False, error="missing_params"), 400

        try:
            result = store.verified_record_event(
                proof_id=proof_id,
                event_type=event_type,
                proof_token=proof_token,
            )
            return jsonify(ok=True, **result)
        except EarnError as exc:
            code = 400
            err = str(exc)
            if err in ("proof_expired", "proof_not_found"):
                code = 410
            elif err in ("total_budget_exhausted", "daily_budget_exhausted",
                         "insufficient_escrow_balance"):
                code = 402
            return jsonify(ok=False, error=err), code

    @app.get("/api/earn/ads/campaign/<campaign_id>/report")
    def earn_campaign_report(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            report = store.campaign_report(
                campaign_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **report)

    @app.get("/api/earn/ads/campaign/<campaign_id>/report/daily")
    def earn_campaign_report_daily(campaign_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        days = min(int(request.args.get("days", "30")), 90)
        try:
            daily = store.campaign_report_daily(
                campaign_id, user["earn_user_id"], days=days,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, daily=daily)

    @app.post("/api/earn/checkin")
    def earn_checkin():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.record_checkin(user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/dormancy/status")
    def earn_dormancy_status():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        status = store.dormancy_status(user["earn_user_id"])
        return jsonify(ok=True, **status)

    @app.post("/api/earn/dormancy/evaluate")
    def earn_dormancy_evaluate():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            result = store.evaluate_dormancy(user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.get("/api/earn/referral/code")
    def earn_referral_code():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="not_authenticated"), 401
        code = store.referral_code(user["earn_user_id"])
        return jsonify(ok=True, ref_code=code)

    @app.get("/api/earn/referral/stats")
    def earn_referral_stats():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="not_authenticated"), 401
        uid = user["earn_user_id"]
        stats = store.referral_stats(uid)
        refs = store.referral_list(uid)
        return jsonify(ok=True, **stats, referrals=refs)

    def _t2e_discovery_url() -> str:
        """Operator configured HTTPS-only link to the independent gym SaaS.

        This is a navigation handoff, never a provider payment or THC credit.
        """
        if os.getenv("T2E_OFFERWALL_ENABLED", "0") != "1":
            return ""
        target = os.getenv("T2E_PUBLIC_URL", "").strip()
        try:
            parsed = urlsplit(target)
            hostname = parsed.hostname or ""
            if (parsed.scheme != "https" or not hostname or
                    parsed.username or parsed.password or parsed.fragment or
                    hostname.lower() in {"localhost", "localhost.localdomain"} or
                    hostname.lower().endswith(".local")):
                return ""
            try:
                address = ipaddress.ip_address(hostname)
            except ValueError:
                pass
            else:
                if not address.is_global:
                    return ""
            return target
        except ValueError:
            return ""

    @app.get("/api/earn/providers")
    def earn_providers():
        """Return public availability only; provider credentials stay server-side."""
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        return jsonify(
            ok=True,
            providers=[
                {"id": "cpx", "label": "CPX Research", "kind": "surveys",
                 "enabled": os.getenv("CPX_SURVEYS_BETA_ENABLED", "0") == "1"},
                # Retired as an Earn offerwall after provider rejection. Keep
                # historical receipt identities and ledger processing intact.
                {"id": "bitcotasks", "label": "BitcoTasks", "kind": "offers",
                 "enabled": False},
                {"id": "pure", "label": "PureSpectrum", "kind": "surveys",
                 "enabled": os.getenv("PURE_ENABLED", "0") == "1"},
                {"id": "timewall", "label": "TimeWall", "kind": "tasks",
                 "enabled": os.getenv("TIMEWALL_ENABLED", "0") == "1"
                 and bool(os.getenv("TIMEWALL_PLACEMENT_URL", "").strip())},
                {"id": "train2earn", "label": "Train2Earn · Gym",
                 "kind": "verified_gym_challenges",
                 "enabled": bool(_t2e_discovery_url())},
            ],
        )

    @app.get("/api/earn/t2e/discovery")
    def earn_t2e_discovery():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        url = _t2e_discovery_url()
        if not url:
            return jsonify(ok=False, error="gym_offerwall_not_enabled"), 503
        return jsonify(
            ok=True, provider="train2earn", url=url,
            reward_mode="eligibility_only", thc_credit_enabled=False,
            wallet_required=False,
        )

    @app.get("/api/earn/cpx/offerwall")
    def earn_cpx_offerwall():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        if os.getenv("CPX_SURVEYS_BETA_ENABLED", "0") != "1":
            return jsonify(ok=False, error="cpx_surveys_not_enabled"), 503
        try:
            url = build_cpx_offerwall_url(user["cpx_ext_user_id"])
            return jsonify(ok=True, url=url)
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 503

    @app.get("/api/earn/bitcotasks/offerwall")
    def earn_bitcotasks_offerwall():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        # No new BitcoTasks offerwall traffic, even if an old deployment
        # still has BITCOTASKS_ENABLED=1. Direct-link sponsor ads are separate.
        return jsonify(ok=False, error="bitcotasks_offerwall_retired"), 410

    @app.route("/api/earn/cpx/postback", methods=["GET", "POST"])
    def earn_cpx_postback():
        params = (
            request.values.to_dict()
            if request.values
            else (request.get_json(silent=True) or {})
        )
        trans_id = str(params.get("trans_id") or "").strip()
        user_id = str(params.get("user_id") or "").strip()
        received_hash = str(
            params.get("secure_hash") or params.get("hash") or "",
        ).strip()
        if os.getenv("CPX_POSTBACK_LIVE", "0") != "1":
            return "0", 503
        if not cpx_postback_ip_allowed(
            request.remote_addr, request.headers.get("X-Real-IP"),
        ):
            return "0", 403
        if not verify_cpx_postback_signature(trans_id, received_hash):
            return "0", 403
        try:
            store.record_cpx_receipt(
                trans_id=trans_id,
                cpx_ext_user_id=user_id,
                status=int(params.get("status") or 0),
                amount_local=str(params.get("amount_local") or "0"),
                amount_usd=str(params.get("amount_usd") or ""),
                offer_id=str(
                    params.get("offer_id") or params.get("offer_ID") or "",
                ),
                payload=params,
            )
        except (EarnError, ValueError):
            return "0", 400
        return "1", 200

    @app.route("/api/earn/bitcotasks/postback", methods=["GET", "POST"])
    def earn_bitcotasks_postback():
        """BitcoTasks S2S receiver; never exposed to browser reward claims."""
        params = (
            request.values.to_dict()
            if request.values
            else (request.get_json(silent=True) or {})
        )
        if os.getenv("BITCOTASKS_POSTBACK_LIVE", "0") != "1":
            return "ERROR", 503
        # BitcoTasks requires an exact sub_id match to the opaque ID sent
        # when the offerwall was opened.  Do not strip, truncate, prefix, or
        # otherwise normalize it: a changed ID must fail safely rather than
        # credit a different Earn account.  Accept both documented spellings
        # of the *parameter name*, never an altered parameter value.
        raw_sub_id = params["sub_id"] if "sub_id" in params else params.get("subId", "")
        raw_trans_id = params["trans_id"] if "trans_id" in params else params.get("transId", "")
        sub_id = raw_sub_id if isinstance(raw_sub_id, str) else str(raw_sub_id or "")
        trans_id = raw_trans_id if isinstance(raw_trans_id, str) else str(raw_trans_id or "")
        raw_reward = params.get("reward", "")
        reward = raw_reward if isinstance(raw_reward, str) else str(raw_reward or "")
        raw_signature = params.get("signature", "")
        signature = raw_signature if isinstance(raw_signature, str) else str(raw_signature or "")
        if not verify_bitcotasks_postback_signature(
            sub_id, trans_id, reward, signature,
        ):
            return "ERROR", 403
        # Dashboard connectivity tests must not fabricate a user reward.
        if str(params.get("debug") or "0") == "1":
            return "ok", 200
        try:
            store.record_bitcotasks_receipt(
                trans_id=trans_id,
                provider_user_id=sub_id,
                status=int(params.get("status") or 0),
                reward_thc=reward,
                payout_usd=str(params.get("payout") or ""),
                offer_name=str(params.get("offer_name") or ""),
                offer_type=str(params.get("offer_type") or ""),
                payload=params,
            )
        except (EarnError, ValueError):
            return "ERROR", 400
        return "ok", 200

    @app.get("/api/earn/pure/offerwall")
    def earn_pure_offerwall():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        if os.getenv("PURE_ENABLED", "0") != "1":
            return jsonify(ok=False, error="pure_not_enabled"), 503
        try:
            provider_user_id = store.provider_user_id(
                user["earn_user_id"], "pure",
            )
            return jsonify(
                ok=True,
                provider="pure",
                url=build_pure_offerwall_url(provider_user_id),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 503

    @app.get("/api/earn/timewall/offerwall")
    def earn_timewall_offerwall():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        if os.getenv("TIMEWALL_ENABLED", "0") != "1":
            return jsonify(ok=False, error="timewall_not_enabled"), 503
        try:
            provider_user_id = store.provider_user_id(
                user["earn_user_id"], "timewall",
            )
            return jsonify(
                ok=True,
                provider="timewall",
                url=build_timewall_offerwall_url(provider_user_id),
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 503

    @app.route("/api/earn/timewall/postback", methods=["GET", "POST"])
    def earn_timewall_postback():
        """Receive a signed TimeWall event; disabled until explicitly enabled."""
        live = os.getenv("TIMEWALL_POSTBACK_LIVE", "0") == "1"
        params = (
            request.values.to_dict()
            if request.values
            else (request.get_json(silent=True) or {})
        )
        user_id = str(
            params.get("userId") or params.get("userID")
            or params.get("user_ID") or params.get("user_id") or "",
        ).strip()
        # Preserve the provider's exact revenue string for signature validation.
        revenue_value = params.get("revenue")
        revenue = revenue_value if isinstance(revenue_value, str) else str(revenue_value or "")
        received_hash = str(params.get("hash") or "").strip()
        event_id = str(
            params.get("transactionId") or params.get("transactionID")
            or params.get("txid") or params.get("transaction_id")
            or params.get("withdrawid") or "",
        ).strip()
        if not event_id or not verify_timewall_postback_signature(
            user_id, revenue, received_hash,
        ):
            return "ERROR", 403 if live else 503
        # Keep the disabled/preflight path conservative; once explicitly live,
        # signature validation remains sufficient unless strict IP mode is set.
        if (not live or timewall_enforce_ip_allowlist()) and request.remote_addr not in timewall_allowed_ips():
            return "ERROR", 403 if live else 503
        if not live:
            # Verify genuine callbacks while credits remain disabled. Keep the
            # non-200 response so the provider does not consider a reward paid.
            # Only a fingerprint is logged; no signature/user/IP/raw payload.
            try:
                store.validate_timewall_identity(user_id)
                if len(event_id) > 200:
                    raise EarnError("invalid_timewall_event")
                timewall_reward_amount(revenue)
            except (EarnError, InvalidOperation, ValueError):
                return "ERROR", 503
            event_ref = hashlib.sha256(event_id.encode("utf-8")).hexdigest()[:16]
            logger.info(
                "[TimeWall preflight] verified_callback event_ref=%s "
                "credit_enabled=false ledger_write=false retry_required=true", event_ref,
            )
            return "ERROR", 503
        try:
            store.record_timewall_receipt(
                event_id=event_id,
                provider_user_id=user_id,
                revenue_raw=revenue,
                event_type=str(params.get("type") or ""),
                reason=str(params.get("reason") or ""),
                offer_name=str(params.get("offername") or ""),
                offer_detail=str(params.get("offerdetail") or ""),
                payload=params,
            )
        except (EarnError, ValueError):
            return "ERROR", 400
        return "OK", 200

    @app.route("/api/earn/pure/postback", methods=["GET", "POST"])
    def earn_pure_postback():
        """PureSpectrum S2S completion receiver."""
        params = (
            request.values.to_dict()
            if request.values
            else (request.get_json(silent=True) or {})
        )
        if os.getenv("PURE_POSTBACK_LIVE", "0") != "1":
            return "ERROR", 503
        respondent_id = str(params.get("respondentId") or params.get("memberId") or "").strip()
        trans_id = str(params.get("transId") or params.get("surveyId") or "").strip()
        reward = str(params.get("reward") or params.get("cpi") or "").strip()
        signature = str(params.get("signature") or params.get("hash") or "").strip()
        if not verify_pure_postback_signature(trans_id, respondent_id, signature):
            return "ERROR", 403
        if str(params.get("debug") or "0") == "1":
            return "ok", 200
        status = 2 if str(params.get("status") or "1") == "2" else 1
        try:
            store.record_pure_receipt(
                trans_id=trans_id,
                provider_user_id=respondent_id,
                status=status,
                reward_thc=reward,
                payout_usd=str(params.get("payout") or params.get("cpi") or ""),
                survey_id=str(params.get("surveyId") or ""),
                payload=params,
            )
        except (EarnError, ValueError):
            return "ERROR", 400
        return "ok", 200

    @app.post("/api/earn/session/rotate")
    def earn_session_rotate():
        _, token = _current_user()
        result = store.rotate_session(token)
        if not result:
            return jsonify(ok=False, error="earn_auth_required"), 401
        new_token, expires = result
        response = jsonify(
            ok=True, access_token=new_token, expires_in=_SESSION_TTL,
        )
        return _set_session_cookie(response, new_token)

    # ── Publisher routes (isolated from advertiser and Earn identity) ────

    @app.post("/api/earn/publisher/register")
    def earn_publisher_register():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        provider = str(data.get("provider", "")).strip()
        label = str(data.get("label", "")).strip()
        provider_pub_id = str(data.get("provider_pub_id", "")).strip() or None
        if not provider:
            return jsonify(ok=False, error="missing_provider"), 400
        try:
            result = store.publisher_register(
                user["earn_user_id"], provider, label, provider_pub_id,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result), 201

    @app.get("/api/earn/publisher/list")
    def earn_publisher_list():
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        publishers = store.publisher_get(user["earn_user_id"])
        return jsonify(ok=True, publishers=publishers)

    @app.post("/api/earn/publisher/<publisher_id>/postback")
    def earn_publisher_postback_config(publisher_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        postback_url = str(data.get("postback_url", "")).strip()
        postback_secret = str(data.get("postback_secret", "")).strip() or None
        if not postback_url:
            return jsonify(ok=False, error="missing_postback_url"), 400
        try:
            result = store.publisher_update_postback(
                publisher_id, user["earn_user_id"], postback_url, postback_secret,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/publisher/moderate")
    def earn_publisher_moderate():
        authorized, status, error = _earn_admin_authorized()
        if not authorized:
            return jsonify(ok=False, error=error), status
        data = request.get_json(silent=True) or {}
        publisher_id = str(data.get("publisher_id", "")).strip()
        action = str(data.get("action", "")).strip()
        reason = str(data.get("reason", "")).strip() or None
        if not publisher_id or not action:
            return jsonify(ok=False, error="missing_fields"), 400
        try:
            result = store.publisher_moderate(publisher_id, action, reason)
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result)

    @app.post("/api/earn/publisher/<publisher_id>/placement/add")
    def earn_publisher_placement_add(publisher_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        data = request.get_json(silent=True) or {}
        placement_type = str(data.get("placement_type", "survey")).strip()
        site_url = str(data.get("site_url", "")).strip() or None
        try:
            result = store.publisher_add_placement(
                publisher_id, user["earn_user_id"], placement_type, site_url,
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **result), 201

    @app.get("/api/earn/publisher/<publisher_id>/placements")
    def earn_publisher_placements(publisher_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            placements = store.publisher_get_placements(
                publisher_id, user["earn_user_id"],
            )
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, placements=placements)

    @app.get("/api/earn/publisher/<publisher_id>/report")
    def earn_publisher_report(publisher_id):
        user, _ = _current_user()
        if not user:
            return jsonify(ok=False, error="earn_auth_required"), 401
        try:
            report = store.publisher_report(publisher_id, user["earn_user_id"])
        except EarnError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, **report)

